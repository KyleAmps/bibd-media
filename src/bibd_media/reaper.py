"""Read REAPER tempo markers and source-item timing without changing a project."""

import math
import os
from pathlib import Path
import shlex


class ReaperProjectError(ValueError):
    """Raised when REAPER metadata cannot be used safely."""


def _number(value, description):
    try:
        result = float(value)
    except ValueError as error:
        raise ReaperProjectError("Invalid REAPER {}: {}".format(description, value)) from error
    if not math.isfinite(result):
        raise ReaperProjectError("Invalid REAPER {}: {}".format(description, value))
    return result


def _source_path(project, value):
    try:
        parts = shlex.split(value, posix=False)
    except ValueError as error:
        raise ReaperProjectError("Invalid REAPER source path: {}".format(value)) from error
    if not parts:
        raise ReaperProjectError("Empty REAPER source path.")
    name = parts[0]
    if len(name) >= 2 and name[0] == name[-1] and name[0] in ('"', "'"):
        name = name[1:-1]
    path = Path(name.replace("\\", os.sep)).expanduser()
    if not path.is_absolute():
        path = project.parent / path
    return str(path.resolve()).casefold()


def read_reaper_project(directory, sources):
    """Return tempo markers and first item timing for sources in one .rpp file."""
    directory = Path(directory)
    projects = sorted(
        (path for path in directory.iterdir()
         if path.is_file() and path.suffix.casefold() == ".rpp"),
        key=lambda path: path.name.casefold(),
    )
    if not projects:
        return None
    if len(projects) > 1:
        raise ReaperProjectError(
            "More than one REAPER project is in the source folder: {}. "
            "Keep only the desired .rpp file there.".format(
                ", ".join(path.name for path in projects)
            )
        )
    project = projects[0]
    source_keys = {
        str(Path(source["path"]).resolve()).casefold(): source["media_id"]
        for source in sources
    }
    found = {}
    markers = []
    initial_bpm = None
    stack = []
    item = None
    take = None
    with project.open("r", encoding="utf-8-sig") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            if line.startswith("<"):
                tag = line[1:].split(None, 1)[0].upper()
                if tag == "ITEM" and stack[-1:] == ["TRACK"]:
                    item = {"position": None, "takes": [], "stretch": False}
                    take = {"offset": 0.0, "rate": 1.0, "selected": False,
                            "path": None, "section": False}
                    item["takes"].append(take)
                elif item is not None and tag == "SOURCE" and "SECTION" in line.upper().split():
                    take["section"] = True
                stack.append(tag)
                continue
            if line == ">":
                if not stack:
                    raise ReaperProjectError("Unbalanced REAPER project: {}".format(project.name))
                if stack[-1] == "ITEM" and item is not None:
                    selected = next(
                        (candidate for candidate in item["takes"] if candidate["selected"]),
                        item["takes"][0],
                    )
                    path = selected["path"]
                    if path in source_keys:
                        if item["position"] is None:
                            raise ReaperProjectError("REAPER item is missing its position.")
                        candidate = dict(selected, position=item["position"],
                                         stretch=item["stretch"])
                        current = found.get(path)
                        if current is None or candidate["position"] < current["position"]:
                            found[path] = candidate
                    item = None
                    take = None
                stack.pop()
                continue
            parts = line.split(None, 1)
            key = parts[0]
            value = parts[1] if len(parts) == 2 else ""
            key = key.upper()
            values = value.split()
            if stack == ["REAPER_PROJECT"] and key == "TEMPO":
                if not values:
                    raise ReaperProjectError("REAPER project has an empty TEMPO.")
                initial_bpm = _number(values[0], "tempo")
            elif stack == ["REAPER_PROJECT", "TEMPOENVEX"] and key == "PT":
                if len(values) < 2:
                    raise ReaperProjectError("Incomplete REAPER tempo marker.")
                markers.append((_number(values[0], "marker position"),
                                _number(values[1], "marker tempo")))
            elif item is not None:
                if stack[-1:] == ["ITEM"]:
                    if key == "TAKE":
                        take = {"offset": 0.0, "rate": 1.0,
                                "selected": "SEL" in values, "path": None,
                                "section": False}
                        item["takes"].append(take)
                    elif key == "POSITION" and values:
                        item["position"] = _number(values[0], "item position")
                    elif key == "SOFFS" and values:
                        take["offset"] = _number(values[0], "source offset")
                    elif key == "PLAYRATE" and values:
                        take["rate"] = _number(values[0], "item play rate")
                    elif key == "SM":
                        item["stretch"] = True
                elif stack[-1:] == ["SOURCE"] and key == "FILE":
                    take["path"] = _source_path(project, value)
    if stack:
        raise ReaperProjectError("Unbalanced REAPER project: {}".format(project.name))
    if initial_bpm is None or initial_bpm <= 0:
        raise ReaperProjectError("REAPER project has no valid project BPM.")
    if any(bpm <= 0 for _, bpm in markers):
        raise ReaperProjectError("REAPER project has an invalid tempo marker.")
    if not any(position == 0 for position, _ in markers):
        markers.append((0.0, initial_bpm))
    markers = sorted(set(markers))
    for path, match in found.items():
        if match["section"] or match["stretch"] or match["rate"] <= 0:
            raise ReaperProjectError(
                "The first REAPER item for {} uses a source section, stretch "
                "markers, or an unsupported play rate. Render that item to a "
                "new source before importing.".format(Path(path).name)
            )
    return {
        "path": str(project),
        "markers": [{"position": position, "bpm": bpm} for position, bpm in markers],
        "alignments": {
            source_keys[path]: {
                "position": match["position"], "offset": match["offset"],
                "rate": match["rate"],
            }
            for path, match in found.items()
        },
    }
