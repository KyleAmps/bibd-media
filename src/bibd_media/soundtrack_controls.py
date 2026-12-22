"""Review controls for an independently positioned reference soundtrack."""

import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from bibd_media import dialogs as messagebox
from bibd_media.soundtrack import soundtrack_position
from bibd_media.visual_theme import BACKGROUND, GOLD, TEXT, wrap_to_width


class SoundtrackControls(ttk.LabelFrame):
    def __init__(self, parent, on_browse, on_clear, on_change):
        super().__init__(parent, text="Reference audio", padding=5)
        self.on_browse = on_browse
        self.on_clear = on_clear
        self.on_change = on_change
        self.reference = None
        self.waveform = []
        self.bpm = None
        self.origin = 0.0
        self.position = 0.0
        self.snap = tk.BooleanVar(value=True)
        self.mute = tk.BooleanVar(value=True)
        self.position_var = tk.DoubleVar(value=0.0)
        self.position_text = tk.StringVar(value="0.000")
        self.status = tk.StringVar(value="Optional: choose an audio track for video review.")

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        self.browse_button = ttk.Button(controls, text="Choose audio…", command=on_browse)
        self.browse_button.pack(side="left")
        self.clear_button = ttk.Button(
            controls, text="Remove", command=on_clear, state="disabled"
        )
        self.clear_button.pack(side="left", padx=5)
        status_label = ttk.Label(
            controls, textvariable=self.status, wraplength=400, justify="left"
        )
        status_label.pack(side="left", fill="x", expand=True)
        wrap_to_width(status_label)

        self.editor = ttk.Frame(self)
        settings = ttk.Frame(self.editor)
        settings.pack(fill="x")
        ttk.Checkbutton(
            settings, text="Snap to BPM", variable=self.snap, command=self._snap_changed
        ).pack(side="left")
        ttk.Button(
            settings, text="Set beat at marker", command=self._set_beat_anchor,
        ).pack(side="left", padx=5)
        ttk.Checkbutton(
            settings, text="Mute video audio", variable=self.mute, command=self._mix_changed,
        ).pack(side="left", padx=5)
        ttk.Label(settings, text="Start (seconds)").pack(side="left", padx=(5, 0))
        entry = ttk.Entry(settings, textvariable=self.position_text, width=9)
        entry.pack(side="left", padx=5)
        entry.bind("<Return>", self._apply_position_text)
        ttk.Button(settings, text="Set", command=self._apply_position_text).pack(side="left")
        self.canvas = tk.Canvas(
            self.editor, height=48, background=BACKGROUND, highlightthickness=0
        )
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _event: self._draw())
        self.canvas.bind("<Button-1>", self._canvas_position)
        self.canvas.bind("<B1-Motion>", self._canvas_position)
        self.scale = ttk.Scale(
            self.editor, from_=0, to=1, variable=self.position_var,
            command=self._scale_position,
        )
        self.scale.pack(fill="x")

    def set_audio(self, reference, waveform, bpm):
        self.reference = dict(reference)
        self.waveform = waveform
        self.bpm = float(bpm)
        self.origin = 0.0
        self.position = 0.0
        self.position_var.set(0.0)
        self.position_text.set("0.000")
        self.scale.configure(to=reference["duration"])
        self.clear_button.configure(state="normal")
        self.editor.pack(fill="x")
        self._update_status()
        self._draw()

    def clear(self):
        self.reference = None
        self.waveform = []
        self.position = 0.0
        self.clear_button.configure(state="disabled")
        self.editor.pack_forget()
        self.status.set("Optional: choose an audio track for video review.")

    def snapshot(self):
        if self.reference is None:
            return None
        return dict(
            self.reference, position=self.position,
            mute_video_audio=self.mute.get(),
        )

    def set_position(self, value):
        if self.reference is None:
            return
        position = soundtrack_position(
            float(value), self.reference["duration"], self.bpm,
            snap=self.snap.get(), origin=self.origin,
        )
        changed = not math.isclose(position, self.position, abs_tol=1e-9)
        self.position = position
        self.position_var.set(position)
        self.position_text.set("{:.3f}".format(position))
        self._update_status()
        self._draw()
        if changed:
            self.on_change()

    def _scale_position(self, value):
        self.set_position(float(value))

    def _canvas_position(self, event):
        if self.reference is None:
            return
        width = max(1, self.canvas.winfo_width() - 16)
        self.set_position((event.x - 8) / width * self.reference["duration"])

    def _apply_position_text(self, _event=None):
        try:
            self.set_position(float(self.position_text.get()))
        except ValueError as error:
            messagebox.showerror("Invalid audio position", str(error))
        return "break"

    def _snap_changed(self):
        self.set_position(self.position)

    def _set_beat_anchor(self):
        self.origin = self.position
        self.status.set(
            "{} — beat anchor {:.3f}s; video starts at {:.3f}s".format(
                Path(self.reference["path"]).name, self.origin, self.position
            )
        )

    def _mix_changed(self):
        if self.reference is not None:
            self.on_change()

    def _update_status(self):
        self.status.set(
            "{} — video starts at {:.3f}s; beat anchor {:.3f}s".format(
                Path(self.reference["path"]).name, self.position, self.origin
            )
        )

    def _draw(self):
        self.canvas.delete("all")
        if self.reference is None:
            return
        width = max(1, self.canvas.winfo_width() - 16)
        height = max(1, self.canvas.winfo_height())
        center = height / 2
        self.canvas.create_line(8, center, width + 8, center, fill=TEXT)
        count = len(self.waveform)
        for index, (minimum, maximum) in enumerate(self.waveform):
            x = 8 + width * index / max(1, count - 1)
            self.canvas.create_line(
                x, center - maximum / 32768 * (center - 3),
                x, center - minimum / 32768 * (center - 3), fill="#8de1d6",
            )
        marker = 8 + width * self.position / self.reference["duration"]
        self.canvas.create_line(marker, 0, marker, height, fill=GOLD, width=2)
