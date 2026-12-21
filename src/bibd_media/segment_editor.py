"""Scrollable, low-resolution media timelines and editable segment markers."""

import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from bibd_media import dialogs as messagebox
from bibd_media.visual_theme import BACKGROUND, wrap_to_width


class SegmentEditor(ttk.Frame):
    WIDTH = 720
    HEIGHT = 100
    MARGIN = 8

    def __init__(self, parent, on_changed, on_preview):
        super().__init__(parent)
        self.on_changed = on_changed
        self.on_preview = on_preview
        self.sources = {}
        self.selections = {}
        self.widgets = {}
        self.selected = None
        self.dragging = None
        self.drag_changed = False
        self.adding = False
        self.bpm = None
        self.beats = tk.StringVar(value="4")
        self.free = tk.BooleanVar(value=False)
        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Label(controls, text="New segment length (beats)").pack(side="left")
        ttk.Spinbox(
            controls, from_=1, to=10000, width=6, textvariable=self.beats
        ).pack(side="left", padx=6)
        ttk.Checkbutton(
            controls, text="Free resizing (no beat snap)", variable=self.free
        ).pack(side="left", padx=8)
        ttk.Button(
            controls, text="Add segment at next click", command=self._start_add
        ).pack(side="left", padx=8)
        ttk.Button(
            controls, text="Remove selected segment", command=self.remove_selected
        ).pack(side="left", padx=8)
        instructions = ttk.Label(
            self, text="Click a timeline to add a segment. Drag its start or "
            "end marker to adjust it; click a segment to select it.",
        )
        instructions.pack(anchor="w", fill="x", pady=5)
        wrap_to_width(instructions)
        playback = ttk.Frame(self)
        playback.pack(fill="x", pady=(0, 5))
        self.play_button = ttk.Button(
            playback, text="Play selected segment", command=self._play_selected,
            state="disabled",
        )
        self.play_button.pack(side="left")
        self.stop_button = ttk.Button(
            playback, text="Stop preview", command=self._stop_preview,
            state="disabled",
        )
        self.stop_button.pack(side="left", padx=5)
        self.playback_status = tk.StringVar(value="Select a segment to hear it.")
        playback_note = ttk.Label(playback, textvariable=self.playback_status)
        playback_note.pack(side="left", fill="x", expand=True, padx=5)
        wrap_to_width(playback_note)
        outer = ttk.Frame(self)
        outer.pack(fill="both", expand=True)
        self.scroll = tk.Canvas(outer, background=BACKGROUND, highlightthickness=0)
        bar = ttk.Scrollbar(outer, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.scroll.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.scroll)
        self.body_window = self.scroll.create_window(
            (0, 0), window=self.body, anchor="nw"
        )
        self.body.bind(
            "<Configure>",
            lambda _event: self.scroll.configure(
                scrollregion=self.scroll.bbox("all")
            ),
        )
        self.scroll.bind(
            "<Configure>",
            lambda event: self.scroll.itemconfigure(
                self.body_window, width=max(event.width, self.WIDTH + 40)
            ),
        )

    def set_sources(self, sources, bpm):
        self._stop_preview()
        for child in self.body.winfo_children():
            child.destroy()
        self.sources = {source["media_id"]: source for source in sources}
        self.selections = {source["media_id"]: [] for source in sources}
        self.widgets = {}
        self.selected = None
        self.dragging = None
        self.drag_changed = False
        self.adding = False
        self.play_button.configure(state="disabled")
        self.stop_button.configure(state="disabled")
        self.playback_status.set("Select a segment to hear it.")
        self.bpm = float(bpm)
        for index, source in enumerate(sources, 1):
            media_id = source["media_id"]
            box = ttk.LabelFrame(
                self.body, text="{} - {}".format(index, Path(source["path"]).name),
                padding=5,
            )
            box.pack(fill="x", pady=4)
            canvas = tk.Canvas(
                box, width=self.WIDTH + 2 * self.MARGIN, height=self.HEIGHT,
                background="#20252b", highlightthickness=0,
            )
            canvas.pack(anchor="w")
            status = ttk.Label(box, text="Preparing visual preview...")
            status.pack(anchor="w")
            detail = ttk.Label(box, text="No segment selected.")
            detail.pack(anchor="w")
            self.widgets[media_id] = {
                "canvas": canvas, "status": status, "detail": detail, "preview": None,
                "images": [],
            }
            canvas.bind(
                "<Button-1>",
                lambda event, key=media_id: self._press(key, event.x),
            )
            canvas.bind(
                "<B1-Motion>",
                lambda event, key=media_id: self._drag(key, event.x),
            )
            canvas.bind("<ButtonRelease-1>", lambda _event: self._release())
            self._draw(media_id)

    def set_preview(self, media_id, kind, preview):
        widget = self.widgets[media_id]
        widget["preview"] = (kind, preview)
        widget["images"] = (
            [tk.PhotoImage(data=frame, format="PPM") for frame in preview]
            if kind == "video" else []
        )
        widget["status"].configure(
            text="Duration {:.2f}s{}".format(
                self.sources[media_id]["duration_seconds"],
                " — " + self.sources[media_id]["grid_note"]
                if self.sources[media_id].get("grid_note") else "",
            ),
        )
        self._draw(media_id)

    def set_preview_error(self, media_id, error):
        self.widgets[media_id]["status"].configure(
            text="Preview failed: {}".format(error)
        )

    def _time(self, media_id, x):
        duration = self.sources[media_id]["duration_seconds"]
        return min(duration, max(0.0, (x - self.MARGIN) / self.WIDTH * duration))

    def _x(self, media_id, seconds):
        return self.MARGIN + self.WIDTH * seconds / self.sources[media_id][
            "duration_seconds"
        ]

    def _grid(self, media_id):
        source = self.sources[media_id]
        return (
            source.get("snap_origin_seconds", 0.0),
            source.get("snap_beat_seconds", 60.0 / self.bpm),
        )

    def _snap(self, media_id, seconds):
        if self.free.get():
            return seconds
        origin, beat = self._grid(media_id)
        duration = self.sources[media_id]["duration_seconds"]
        first = math.ceil((0.0 - origin) / beat - 1e-10)
        last = math.floor((duration - origin) / beat + 1e-10)
        if first > last:
            raise ValueError("No beat-grid point lies within this source.")
        index = min(last, max(first, round((seconds - origin) / beat)))
        return min(duration, max(0.0, origin + index * beat))

    def _press(self, media_id, x):
        self.drag_changed = False
        windows = self.selections[media_id]
        for index in (() if self.adding else reversed(range(len(windows)))):
            window = windows[index]
            start = self._x(media_id, window["start_seconds"])
            end = self._x(media_id, window["end_seconds"])
            if start - 6 <= x <= end + 6:
                self.selected = (media_id, index)
                self.dragging = (
                    "start" if abs(x - start) <= abs(x - end) else "end"
                ) if min(abs(x - start), abs(x - end)) <= 6 else None
                self._draw_all()
                self._play_selected()
                return
        try:
            beats = int(self.beats.get())
            if beats < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid length", "Enter a positive number of beats.")
            return
        duration = self.sources[media_id]["duration_seconds"]
        length = beats * self._grid(media_id)[1]
        if not self.free.get() and length > duration:
            messagebox.showerror(
                "Segment too long",
                "Choose fewer beats for this source or enable free resizing.",
            )
            return
        try:
            start = self._snap(media_id, self._time(media_id, x))
        except ValueError as error:
            messagebox.showerror("Cannot snap segment", str(error))
            return
        if start >= duration or (
            not self.free.get() and start + length > duration + 1e-9
        ):
            messagebox.showerror(
                "Segment does not fit",
                "Choose an earlier start or a shorter length.",
            )
            return
        windows.append({
            "media_id": media_id, "start_seconds": start,
            "end_seconds": min(duration, start + length),
        })
        self.adding = False
        self.selected = (media_id, len(windows) - 1)
        self.dragging = None
        self.on_changed()
        self._draw_all()
        self._play_selected()

    def _start_add(self):
        self.adding = True

    def _drag(self, media_id, x):
        if self.selected is None or self.selected[0] != media_id or not self.dragging:
            return
        window = self.selections[media_id][self.selected[1]]
        duration = self.sources[media_id]["duration_seconds"]
        try:
            position = self._snap(media_id, self._time(media_id, x))
        except ValueError as error:
            messagebox.showerror("Cannot snap segment", str(error))
            return
        position = min(duration, max(0.0, position))
        if (
            self.dragging == "start"
            and position < window["end_seconds"]
            and position != window["start_seconds"]
        ):
            if not self.drag_changed:
                self._stop_preview()
            window["start_seconds"] = position
        elif (
            self.dragging == "end"
            and position > window["start_seconds"]
            and position != window["end_seconds"]
        ):
            if not self.drag_changed:
                self._stop_preview()
            window["end_seconds"] = position
        else:
            return
        self.drag_changed = True
        self.on_changed()
        self._draw(media_id)

    def _release(self):
        self.dragging = None
        if self.drag_changed:
            self.drag_changed = False
            self._play_selected()

    def _play_selected(self):
        if self.selected is None:
            return
        media_id, index = self.selected
        self.play_button.configure(state="normal")
        self.stop_button.configure(state="normal")
        self.on_preview(
            self.sources[media_id], dict(self.selections[media_id][index])
        )

    def _stop_preview(self):
        self.on_preview(None, None)

    def remove_selected(self):
        if self.selected is None:
            messagebox.showinfo("Select a segment", "Click a segment to select it.")
            return
        media_id, index = self.selected
        self._stop_preview()
        del self.selections[media_id][index]
        self.selected = None
        self.dragging = None
        self.drag_changed = False
        self.play_button.configure(state="disabled")
        self.stop_button.configure(state="disabled")
        self.playback_status.set("Select a segment to hear it.")
        self.on_changed()
        self._draw(media_id)

    def get_selections(self):
        return [
            dict(window)
            for media_id in self.sources
            for window in self.selections[media_id]
        ]

    def _draw_all(self):
        for media_id in self.widgets:
            self._draw(media_id)

    def _draw(self, media_id):
        widget = self.widgets[media_id]
        canvas = widget["canvas"]
        canvas.delete("all")
        preview = widget["preview"]
        if preview and preview[0] == "audio":
            bins = preview[1]
            for index, (low, high) in enumerate(bins):
                x = self.MARGIN + (index + 0.5) * self.WIDTH / len(bins)
                canvas.create_line(
                    x, 48 - high / 32768 * 36, x, 48 - low / 32768 * 36,
                    fill="#79c5e8",
                )
        elif preview and preview[0] == "video":
            for index, image in enumerate(widget["images"]):
                x = self.MARGIN + (index + 0.5) * self.WIDTH / len(widget["images"])
                canvas.create_image(x, 38, image=image)
        canvas.create_line(self.MARGIN, 77, self.MARGIN + self.WIDTH, 77, fill="white")
        duration = self.sources[media_id]["duration_seconds"]
        canvas.create_text(self.MARGIN, 90, text="0:00", anchor="w", fill="white")
        canvas.create_text(
            self.MARGIN + self.WIDTH, 90,
            text="{:.2f}s".format(duration), anchor="e", fill="white",
        )
        for index, window in enumerate(self.selections[media_id]):
            start = self._x(media_id, window["start_seconds"])
            end = self._x(media_id, window["end_seconds"])
            color = "#ffcc66" if self.selected == (media_id, index) else "#75e59a"
            canvas.create_rectangle(start, 5, end, 76, outline=color, width=2)
            canvas.create_line(start, 5, start, 76, fill=color, width=3)
            canvas.create_line(end, 5, end, 76, fill=color, width=3)
            label = canvas.create_text(
                (start + end) / 2, 12, fill=color,
                text="{:.2f}-{:.2f}s".format(
                    window["start_seconds"], window["end_seconds"]
                ),
            )
            left, top, right, bottom = canvas.bbox(label)
            shift = max(0, -left) - max(0, right - int(canvas["width"]))
            if shift:
                canvas.move(label, shift, 0)
                left, top, right, bottom = canvas.bbox(label)
            backdrop = canvas.create_rectangle(
                left - 2, top, right + 2, bottom,
                fill="#20252b", outline="",
            )
            canvas.tag_lower(backdrop, label)
        if self.selected is not None and self.selected[0] == media_id:
            window = self.selections[media_id][self.selected[1]]
            duration = window["end_seconds"] - window["start_seconds"]
            beats = duration / self._grid(media_id)[1]
            widget["detail"].configure(
                text="Selected: {:.3f}s, {:.3f} beats ({:.3f} bars at 4 beats/bar)".format(
                    duration, beats, beats / 4
                )
            )
        else:
            widget["detail"].configure(text="No segment selected.")
