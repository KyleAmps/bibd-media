"""Offline Tkinter interface for the complete local media pilot."""

import json
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from bibd_media.catalog import Catalog
from bibd_media.compare import (
    create_review_session,
    resume_pending,
    run_interactive_session,
)
from bibd_media.config import load_config, nested
from bibd_media.ffmpeg import missing_ffmpeg_tools
from bibd_media.memory import minimum_free_ram_mb_for_media_type
from bibd_media.render import LazyProxyRenderer

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText
except ImportError:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None
    ScrolledText = None


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "configs" / "example.yaml"
REVIEW_SECONDS_PER_COMPARISON = 90
ETA_STAGE_ORDER = ("ingest", "cut", "design", "review", "rank", "render")


class GuiRunError(RuntimeError):
    """Raised when a CLI step cannot be completed by the desktop UI."""


def format_eta(seconds):
    if seconds is None:
        return "estimating"
    seconds = max(0, int(round(seconds)))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return "{}h {}m".format(hours, minutes)
    if minutes:
        return "{}m {}s".format(minutes, seconds)
    return "{}s".format(seconds)


def estimate_initial_seconds(file_count, total_bytes, review_budget):
    ingest_seconds = max(
        3.0, file_count * 0.35 + total_bytes / (25 * 1024 * 1024)
    )
    cut_seconds = max(5.0, total_bytes / (8 * 1024 * 1024))
    return (
        ingest_seconds + cut_seconds + 2.0
        + review_budget * REVIEW_SECONDS_PER_COMPARISON + 10.0
    )


def estimate_cut_seconds(media_records, clip_duration, media_type):
    full_clip_count = sum(
        int(record["duration_seconds"] // clip_duration)
        for record in media_records
    )
    clip_seconds = full_clip_count * clip_duration
    speed_factor = 0.05 if media_type == "audio" else 0.8
    return max(3.0, clip_seconds * speed_factor)


def choose_treatment_clip_ids(media_records, clips, treatment_count):
    source_paths = {
        record["media_id"]: record["path"] for record in media_records
    }
    ordered = sorted(
        clips,
        key=lambda clip: (
            source_paths[clip["media_id"]].casefold(),
            clip["ordinal"],
            clip["clip_id"],
        ),
    )
    selected = []
    selected_ids = set()
    selected_sources = set()
    for clip in ordered:
        media_id = clip["media_id"]
        if media_id not in selected_sources:
            selected.append(clip["clip_id"])
            selected_ids.add(clip["clip_id"])
            selected_sources.add(media_id)
            if len(selected) == treatment_count:
                return selected
    for clip in ordered:
        if clip["clip_id"] not in selected_ids:
            selected.append(clip["clip_id"])
            if len(selected) == treatment_count:
                return selected
    raise GuiRunError(
        "The selected folder produced {} clips; this pilot needs {}. "
        "Choose a longer folder or reduce the configured design.".format(
            len(ordered), treatment_count
        )
    )


def _resolve_project_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _open_local_path(path):
    resolved = str(Path(path).expanduser().resolve())
    if sys.platform == "win32":
        os.startfile(resolved)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", resolved], shell=False)
    else:
        subprocess.Popen(["xdg-open", resolved], shell=False)


class MediaPipelineGUI:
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
        self.clip_folder = _resolve_project_path(
            nested(self.config, "project", "clips", default="data/clips")
        )
        self.proxy_folder = _resolve_project_path(
            nested(self.config, "project", "proxies", default="data/proxies")
        )
        self.events = queue.Queue()
        self.worker = None
        self.busy = False
        self.closing = False
        self.current_review = None
        self.output_folder = None
        self.output_file = None
        self.stage_started = None
        self.stage_eta = None
        self.stage_label = "Ready"
        self.path_var = tk.StringVar()
        self.media_type_var = tk.StringVar(value="audio")
        self.status_var = tk.StringVar(value="Choose a folder of media files.")
        self.eta_var = tk.StringVar(value="Estimated time appears when a run starts.")
        self.session_var = tk.StringVar()
        self.review_var = tk.StringVar()
        self._build_window()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_events)
        self.root.after(1000, self._update_eta)

    def _build_window(self):
        self.root.title("bibd-media")
        self.root.minsize(720, 590)
        self.root.geometry("820x720")
        main = ttk.Frame(self.root, padding=16)
        main.pack(fill="both", expand=True)

        ttk.Label(
            main, text="Audio/video pilot", font=("Segoe UI", 18, "bold")
        ).pack(anchor="w")
        ttk.Label(
            main,
            text=(
                "Select a media folder to prepare clips, build the configured "
                "BIBD pilot, compare candidates, and rank the results."
            ),
            wraplength=760,
        ).pack(anchor="w", pady=(4, 14))

        source = ttk.LabelFrame(main, text="Source", padding=10)
        source.pack(fill="x")
        ttk.Label(source, text="Folder").grid(row=0, column=0, sticky="w")
        self.path_entry = ttk.Entry(source, textvariable=self.path_var)
        self.path_entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.browse_button = ttk.Button(
            source, text="Browse…", command=self._browse
        )
        self.browse_button.grid(row=1, column=1, sticky="ew")
        ttk.Label(source, text="Media type").grid(
            row=2, column=0, sticky="w", pady=(8, 0)
        )
        self.media_type_box = ttk.Combobox(
            source,
            textvariable=self.media_type_var,
            values=("audio", "video"),
            state="readonly",
            width=12,
        )
        self.media_type_box.grid(row=3, column=0, sticky="w")
        source.columnconfigure(0, weight=1)

        actions = ttk.Frame(main)
        actions.pack(fill="x", pady=10)
        self.run_button = ttk.Button(
            actions, text="Run full pilot", command=self._start_full_run
        )
        self.run_button.pack(side="left")
        clip_duration = nested(
            self.config, "project", "clip_duration_seconds", default=15
        )
        review_budget = nested(
            self.config, "design", "review_budget", default=63
        )
        ttk.Label(
            actions,
            text=(
                "Configured clips: {}s; review budget: {}. ETA starts at "
                "90 seconds per comparison and adapts.".format(
                    clip_duration, review_budget
                )
            ),
            wraplength=570,
        ).pack(side="left", padx=12)

        resume = ttk.LabelFrame(main, text="Resume a paused review", padding=10)
        resume.pack(fill="x", pady=(0, 10))
        ttk.Label(resume, text="Session ID").pack(side="left")
        self.session_entry = ttk.Entry(resume, textvariable=self.session_var)
        self.session_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.resume_button = ttk.Button(
            resume, text="Resume and rank", command=self._start_resume
        )
        self.resume_button.pack(side="right")

        activity = ttk.LabelFrame(main, text="Progress", padding=10)
        activity.pack(fill="x")
        self.status_label = ttk.Label(
            activity, textvariable=self.status_var, wraplength=750
        )
        self.status_label.pack(anchor="w")
        self.progress = ttk.Progressbar(
            activity, mode="indeterminate", maximum=100
        )
        self.progress.pack(fill="x", pady=(8, 4))
        ttk.Label(activity, textvariable=self.eta_var).pack(anchor="w")

        self.review_frame = ttk.LabelFrame(
            main, text="Blind comparison", padding=10
        )
        ttk.Label(
            self.review_frame,
            textvariable=self.review_var,
            wraplength=740,
        ).pack(anchor="w")
        play = ttk.Frame(self.review_frame)
        play.pack(fill="x", pady=8)
        self.play_a_button = ttk.Button(
            play, text="Play A", command=lambda: self._play_review("a")
        )
        self.play_a_button.pack(side="left")
        self.play_b_button = ttk.Button(
            play, text="Play B", command=lambda: self._play_review("b")
        )
        self.play_b_button.pack(side="left", padx=8)
        choices = ttk.Frame(self.review_frame)
        choices.pack(fill="x")
        for text, value in (
            ("A preferred", "a"),
            ("B preferred", "b"),
            ("Tie", "tie"),
            ("Skip / pause", "skip"),
        ):
            ttk.Button(
                choices, text=text,
                command=lambda choice=value: self._submit_review(choice),
            ).pack(side="left", padx=(0, 8))
        self.review_frame.pack_forget()

        outputs = ttk.LabelFrame(main, text="Outputs", padding=10)
        outputs.pack(fill="x", pady=(10, 0))
        self.output_label = ttk.Label(
            outputs, text="The ranked sequence will appear here after reviews.",
            wraplength=600,
        )
        self.output_label.pack(side="left", fill="x", expand=True)
        self.open_clips_button = ttk.Button(
            outputs, text="Open clips", command=self._open_clips,
            state="disabled",
        )
        self.open_clips_button.pack(side="right", padx=(8, 0))
        self.open_output_button = ttk.Button(
            outputs, text="Open output folder", command=self._open_output_folder,
            state="disabled",
        )
        self.open_output_button.pack(side="right", padx=(8, 0))
        self.play_output_button = ttk.Button(
            outputs, text="Play ranked sequence", command=self._play_output,
            state="disabled",
        )
        self.play_output_button.pack(side="right")

        self.log = ScrolledText(main, height=8, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, pady=(10, 0))

    def _browse(self):
        selected = filedialog.askdirectory(
            title="Choose a folder containing audio or video files",
            initialdir=self.path_var.get() or str(PROJECT_ROOT),
        )
        if selected:
            self.path_var.set(selected)

    def _append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.run_button.configure(state=state)
        self.resume_button.configure(state=state)
        self.browse_button.configure(state=state)
        self.media_type_box.configure(state="disabled" if busy else "readonly")
        if busy:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.configure(mode="indeterminate")

    def _start_worker(self, target, *args):
        if self.busy:
            return
        self._clear_log()
        missing_tools = missing_ffmpeg_tools()
        if missing_tools:
            missing = ", ".join(missing_tools)
            self.status_var.set("FFmpeg is required before processing can start.")
            self._append_log("Required FFmpeg tools missing: " + missing)
            messagebox.showerror(
                "FFmpeg is not available",
                "The required command(s) are missing from PATH: {}.\n\n"
                "Install a full FFmpeg build, then restart VS Code so the GUI "
                "receives the updated PATH. On Windows, you can install one "
                "from PowerShell with:\n\n"
                "winget install --id Gyan.FFmpeg.Shared --exact\n\n"
                "Then verify `ffmpeg -version` and `ffprobe -version` in a "
                "new PowerShell window.".format(missing),
            )
            return
        self._set_busy(True)
        self.review_frame.pack_forget()
        self.stage_label = "Scanning selected folder"
        self.stage_started = time.monotonic()
        self.stage_eta = None
        self.status_var.set("Scanning selected folder…")
        self.eta_var.set("Estimated time remaining: calibrating")
        self.worker = threading.Thread(
            target=target, args=args, daemon=True
        )
        self.worker.start()

    def _start_full_run(self):
        directory = Path(self.path_var.get()).expanduser()
        if not directory.is_dir():
            messagebox.showerror(
                "Choose a folder", "Enter or browse to an existing media folder."
            )
            return
        self._start_worker(
            self._run_full_pipeline,
            directory.resolve(),
            self.media_type_var.get(),
        )

    def _start_resume(self):
        session_id = self.session_var.get().strip()
        if not session_id:
            messagebox.showerror(
                "Session ID required",
                "Enter a comparison session ID to resume.",
            )
            return
        self._start_worker(self._resume_pipeline, session_id)

    def _emit(self, event):
        self.events.put(event)

    def _run_cli(self, arguments):
        command = [
            sys.executable, "-m", "bibd_media.cli",
            "--config", str(CONFIG_PATH),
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
            message = completed.stderr.strip() or completed.stdout.strip()
            raise GuiRunError(message or "CLI command failed")
        try:
            return json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            raise GuiRunError(
                "CLI returned invalid JSON: {}".format(error)
            ) from error

    def _emit_stage(self, label, estimate_seconds):
        self._emit({
            "kind": "stage",
            "label": label,
            "remaining_seconds": estimate_seconds,
        })

    def _initial_estimates(self, file_count, total_bytes, review_budget):
        ingest = max(
            3.0, file_count * 0.35 + total_bytes / (25 * 1024 * 1024)
        )
        cut = max(5.0, total_bytes / (8 * 1024 * 1024))
        return {
            "ingest": ingest,
            "cut": cut,
            "design": 2.0,
            "review": review_budget * REVIEW_SECONDS_PER_COMPARISON,
            "rank": 10.0,
            "render": 8.0,
        }

    def _remaining_estimate(self, estimates, current):
        start = ETA_STAGE_ORDER.index(current)
        return sum(estimates[name] for name in ETA_STAGE_ORDER[start:])

    def _run_timed_cli(self, stage, label, estimates, arguments):
        self._emit_stage(
            label, self._remaining_estimate(estimates, stage)
        )
        started = time.monotonic()
        result = self._run_cli(arguments)
        estimates[stage] = time.monotonic() - started
        return result

    def _run_full_pipeline(self, directory, media_type):
        try:
            source_files = [
                path for path in directory.rglob("*")
                if path.is_file() and path.name != ".gitkeep"
            ]
            total_bytes = sum(path.stat().st_size for path in source_files)
            if not source_files:
                raise GuiRunError("The selected directory contains no files.")
            review_budget = nested(
                self.config, "design", "review_budget", default=63
            )
            estimates = self._initial_estimates(
                len(source_files), total_bytes, review_budget
            )
            database_arg = ["--database", str(self.database)]
            ingested = self._run_timed_cli(
                "ingest",
                "Scanning and registering media files",
                estimates,
                ["ingest"] + database_arg
                + ["--media-type", media_type, str(directory)],
            )
            if ingested.get("skipped"):
                self._emit({
                    "kind": "log",
                    "text": "{} unsupported or wrong-type file(s) were "
                            "skipped.".format(len(ingested["skipped"])),
                })
            if not ingested.get("ingested"):
                raise GuiRunError("No supported media files were found.")

            clip_duration = nested(
                self.config, "project", "clip_duration_seconds", default=15
            )
            estimates["cut"] = estimate_cut_seconds(
                ingested["ingested"], clip_duration, media_type
            )
            cut = self._run_timed_cli(
                "cut",
                "Cutting normalized clips",
                estimates,
                ["cut"] + database_arg + [
                    "--media-type", media_type,
                    "--clip-duration", str(clip_duration),
                ] + [
                    argument
                    for record in ingested["ingested"]
                    for argument in ("--source-path", record["path"])
                ],
            )
            selected_media_ids = {
                record["media_id"] for record in ingested["ingested"]
            }
            selected_clips = [
                clip for clip in cut["clips"]
                if clip["media_id"] in selected_media_ids
            ]
            if not selected_clips:
                raise GuiRunError(
                    "No full-length clips were produced. Check that the "
                    "selected sources contain a complete clip."
                )
            self._emit({
                "kind": "log",
                "text": "Prepared {} clip(s) from the selected folder."
                        .format(len(selected_clips)),
            })

            support = nested(
                self.config, "design", "support", default={}
            )
            if support.get("type") != "projective_plane":
                raise GuiRunError(
                    "The GUI pilot currently requires projective-plane support."
                )
            plane_order = int(support.get("order", 2))
            treatment_count = plane_order * plane_order + plane_order + 1
            treatment_ids = choose_treatment_clip_ids(
                ingested["ingested"], selected_clips, treatment_count
            )
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", delete=False
            ) as selection_file:
                json.dump(treatment_ids, selection_file)
                selection_path = Path(selection_file.name)
            try:
                design = self._run_timed_cli(
                    "design",
                    "Building and validating the BIBD design",
                    estimates,
                    ["design"] + database_arg + [
                        "--media-type", media_type,
                        "--plane-order", str(plane_order),
                        "--clip-ids-json", str(selection_path),
                    ],
                )
            finally:
                selection_path.unlink(missing_ok=True)
            session_id = create_review_session(
                Catalog(self.database),
                design["design_id"],
                design["review_budget"],
                seed=0,
            )
            self._emit({
                "kind": "session",
                "session_id": session_id,
                "design_id": design["design_id"],
            })
            self._review_rank_and_render(
                session_id, design["design_id"], media_type, estimates
            )
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _resume_pipeline(self, session_id):
        try:
            catalog = Catalog(self.database)
            session = catalog.get_comparison_session(session_id)
            design = catalog.get_design(session["design_id"])
            pending = len(resume_pending(catalog, session_id))
            estimates = {
                "ingest": 0.0,
                "cut": 0.0,
                "design": 0.0,
                "review": pending * REVIEW_SECONDS_PER_COMPARISON,
                "rank": 10.0,
                "render": 8.0,
            }
            self._emit({
                "kind": "session",
                "session_id": session_id,
                "design_id": session["design_id"],
            })
            self._review_rank_and_render(
                session_id,
                session["design_id"],
                design["media_type"],
                estimates,
            )
        except (
            GuiRunError, OSError, RuntimeError, ValueError, KeyError,
            sqlite3.Error, subprocess.SubprocessError,
        ) as error:
            self._emit({"kind": "error", "text": str(error)})

    def _review_rank_and_render(
        self, session_id, design_id, media_type, estimates
    ):
        catalog = Catalog(self.database)
        pending = resume_pending(catalog, session_id)
        total_reviews = len(pending)
        renderer = LazyProxyRenderer(
            output_dir=self.proxy_folder / ("session-" + session_id),
            media_type=media_type,
            width=nested(
                self.config, "render", media_type, "width", default=640
            ),
            height=nested(
                self.config, "render", media_type, "height", default=360
            ),
            workers=nested(self.config, "render", "workers", default=1),
            threads=nested(
                self.config, "render", "ffmpeg_threads", default=2
            ),
            keep=False,
            minimum_free_ram_mb=self._ram_limit(media_type),
            minimum_free_disk_gb=nested(
                self.config, "render", "minimum_free_disk_gb", default=10
            ),
        )
        review_state = {"paths": {}, "completed": 0, "durations": []}

        def output_fn(text):
            if text.startswith("Open A: "):
                review_state["paths"]["a"] = text[len("Open A: "):]
            elif text.startswith("Open B: "):
                review_state["paths"]["b"] = text[len("Open B: "):]

        def input_fn(_prompt):
            number = review_state["completed"] + 1
            request = {
                "kind": "review",
                "number": number,
                "total": total_reviews,
                "path_a": review_state["paths"].get("a"),
                "path_b": review_state["paths"].get("b"),
                "event": threading.Event(),
                "outcome": None,
            }
            if not request["path_a"] or not request["path_b"]:
                raise GuiRunError(
                    "The comparison renderer did not provide both A/B files."
                )
            self._emit(request)
            started = time.monotonic()
            request["event"].wait()
            elapsed = time.monotonic() - started
            outcome = request["outcome"]
            if outcome != "skip":
                review_state["completed"] += 1
                review_state["durations"].append(elapsed)
            remaining = total_reviews - review_state["completed"]
            average = (
                sum(review_state["durations"])
                / len(review_state["durations"])
                if review_state["durations"]
                else REVIEW_SECONDS_PER_COMPARISON
            )
            estimates["review"] = remaining * average
            self._emit({
                "kind": "review_progress",
                "completed": review_state["completed"],
                "total": total_reviews,
                "remaining_seconds": self._remaining_estimate(
                    estimates, "review"
                ),
            })
            review_state["paths"] = {}
            return outcome

        self._emit_stage(
            "Comparing candidates",
            self._remaining_estimate(estimates, "review"),
        )
        review_started = time.monotonic()
        result = run_interactive_session(
            catalog,
            session_id,
            renderer,
            input_fn=input_fn,
            output_fn=output_fn,
        )
        estimates["review"] = time.monotonic() - review_started
        if result["pending"]:
            self._emit({
                "kind": "paused",
                "session_id": session_id,
                "pending": result["pending"],
            })
            return

        ranked = self._run_timed_cli(
            "rank",
            "Calculating Bradley-Terry and Elo rankings",
            estimates,
            [
                "rank", "--database", str(self.database),
                "--bootstrap-samples", "200", design_id,
            ],
        )
        if not ranked.get("rankings"):
            raise GuiRunError("The ranking command returned no candidates.")
        top = ranked["rankings"][0]
        final_folder = self.proxy_folder / ("ranked-" + session_id)
        rendered = self._run_timed_cli(
            "render",
            "Rendering the top-ranked sequence",
            estimates,
            [
                "render", "--database", str(self.database),
                "--output-dir", str(final_folder), "--keep",
                design_id, top["candidate_id"],
            ],
        )
        self._emit({
            "kind": "complete",
            "session_id": session_id,
            "design_id": design_id,
            "pending": 0,
            "proxy": rendered["proxy"],
            "output_folder": str(final_folder),
            "clip_folder": str(self.clip_folder),
            "rankings": ranked["rankings"][:5],
            "completed_comparisons": ranked["completed_comparisons"],
        })

    def _ram_limit(self, media_type):
        configured = nested(
            self.config, "render", "minimum_free_ram_mb", default=None
        )
        if isinstance(configured, dict):
            return configured[media_type]
        if configured is not None:
            return configured
        return minimum_free_ram_mb_for_media_type(media_type)

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        if self.closing and not self.busy:
            self.root.destroy()
            return
        self.root.after(150, self._poll_events)

    def _handle_event(self, event):
        kind = event["kind"]
        if kind == "stage":
            self.stage_label = event["label"]
            self.stage_eta = event["remaining_seconds"]
            self.stage_started = time.monotonic()
            self.status_var.set(self.stage_label)
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
            self._append_log(self.stage_label + "…")
        elif kind == "log":
            self._append_log(event["text"])
        elif kind == "session":
            self.session_var.set(event["session_id"])
            self._append_log(
                "Review session: {}".format(event["session_id"])
            )
        elif kind == "review":
            if self.closing:
                event["outcome"] = "skip"
                event["event"].set()
                return
            self.progress.stop()
            self.progress.configure(
                mode="determinate", maximum=event["total"],
                value=event["number"] - 1,
            )
            self.review_var.set(
                "Comparison {} of {}. Play A and B in your local media player, "
                "then choose the preferred sequence or a tie.".format(
                    event["number"], event["total"]
                )
            )
            self.current_review = event
            self.play_a_button.configure(state="normal")
            self.play_b_button.configure(state="normal")
            self.review_frame.pack(fill="x", pady=(10, 0))
            self.status_var.set("Waiting for your comparison.")
        elif kind == "review_progress":
            self.progress.configure(
                mode="determinate",
                maximum=max(1, event["total"]),
                value=event["completed"],
            )
            self.stage_eta = event["remaining_seconds"]
            self.stage_started = time.monotonic()
            self.review_frame.pack_forget()
            self.status_var.set(
                "Recorded comparison {} of {}.".format(
                    event["completed"], event["total"]
                )
            )
        elif kind == "paused":
            self._set_busy(False)
            self.current_review = None
            self.status_var.set(
                "Review paused; {} comparison(s) remain.".format(
                    event["pending"]
                )
            )
            self._append_log(
                "Session {} can be resumed from the Session ID field.".format(
                    event["session_id"]
                )
            )
        elif kind == "complete":
            self._set_busy(False)
            self.current_review = None
            self.output_file = Path(event["proxy"])
            self.output_folder = Path(event["output_folder"])
            self.clip_folder = Path(event["clip_folder"])
            self.output_label.configure(text=str(self.output_file))
            self.open_clips_button.configure(state="normal")
            self.open_output_button.configure(state="normal")
            self.play_output_button.configure(state="normal")
            self.status_var.set(
                "Finished: {} comparisons ranked.".format(
                    event["completed_comparisons"]
                )
            )
            self._append_log(
                "Top-ranked sequence: {}".format(self.output_file)
            )
            for index, row in enumerate(event["rankings"], start=1):
                self._append_log(
                    "{}. {}  BT={:.3f}  Elo={:.1f}".format(
                        index,
                        row["candidate_id"],
                        row["bradley_terry"]["rating"],
                        row["elo"],
                    )
                )
        elif kind == "error":
            self._set_busy(False)
            self.current_review = None
            self.review_frame.pack_forget()
            self.status_var.set("The run stopped with an error.")
            self._append_log("ERROR: " + event["text"])
            messagebox.showerror("bibd-media", event["text"])

    def _update_eta(self):
        if self.busy and self.stage_started is not None:
            elapsed = time.monotonic() - self.stage_started
            if self.stage_eta is None:
                text = "Estimated time remaining: calibrating"
            else:
                remaining = self.stage_eta - elapsed
                if remaining < 0:
                    text = "Estimated time remaining: running longer than estimate"
                else:
                    text = "Estimated time remaining: about " + format_eta(remaining)
                if self.stage_label == "Comparing candidates":
                    text += " (updates using your review pace)"
            self.eta_var.set(text)
        elif not self.busy:
            self.eta_var.set("Estimated time appears when a run starts.")
        self.root.after(1000, self._update_eta)

    def _play_review(self, side):
        if self.current_review is None:
            return
        path = self.current_review["path_" + side]
        try:
            _open_local_path(path)
        except OSError as error:
            messagebox.showerror("Cannot play media", str(error))

    def _submit_review(self, outcome):
        request = self.current_review
        if request is None:
            return
        request["outcome"] = outcome
        request["event"].set()
        self.current_review = None
        self.review_frame.pack_forget()

    def _open_clips(self):
        self._open_path(self.clip_folder)

    def _open_output_folder(self):
        if self.output_folder is not None:
            self._open_path(self.output_folder)

    def _play_output(self):
        if self.output_file is not None:
            self._open_path(self.output_file)

    @staticmethod
    def _open_path(path):
        try:
            _open_local_path(path)
        except OSError as error:
            messagebox.showerror("Cannot open path", str(error))

    def _on_close(self):
        if not self.busy:
            self.root.destroy()
            return
        if not messagebox.askyesno(
            "Run in progress",
            "Wait for the current processing step to finish and close? "
            "An active comparison will be skipped.",
        ):
            return
        self.closing = True
        if self.current_review is not None:
            self._submit_review("skip")


def main():
    if tk is None:
        raise SystemExit(
            "Tkinter is unavailable; install a Python build with Tk support."
        )
    root = tk.Tk()
    MediaPipelineGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
