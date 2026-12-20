"""YAML configuration loading and validation."""

from pathlib import Path
import math

import yaml

from bibd_media.memory import MINIMUM_FREE_RAM_MB_BY_TYPE


class ConfigurationError(ValueError):
    """Raised for invalid project configuration."""


def load_config(path):
    config_path = Path(path).expanduser().resolve()
    try:
        with config_path.open("r", encoding="utf-8") as source:
            config = yaml.safe_load(source)
    except yaml.YAMLError as error:
        raise ConfigurationError(
            "configuration is not valid YAML: {}".format(error)
        ) from error
    if not isinstance(config, dict):
        raise ConfigurationError("configuration root must be a mapping")
    validate_config(config)
    return config


def validate_config(config):
    project = config.get("project", {})
    design = config.get("design", {})
    render = config.get("render", {})
    clips = config.get("clips", {})
    if not all(isinstance(value, dict)
               for value in (project, design, render, clips)):
        raise ConfigurationError(
            "project, design, render, and clips sections must be mappings"
        )
    try:
        duration = float(project.get("clip_duration_seconds", 15))
    except (TypeError, ValueError) as error:
        raise ConfigurationError(
            "clip_duration_seconds must be a positive number"
        ) from error
    if not math.isfinite(duration) or duration <= 0:
        raise ConfigurationError("clip_duration_seconds must be positive")

    ordering = design.get("ordering", {})
    support = design.get("support", {})
    if not isinstance(ordering, dict) or not isinstance(support, dict):
        raise ConfigurationError(
            "design ordering and support must be mappings"
        )
    mode = ordering.get("mode", "cyclic")
    if mode not in (
        "all_permutations", "cyclic", "dihedral",
        "group_orbit", "directed_design",
    ):
        raise ConfigurationError("unsupported ordering mode: {}".format(mode))
    review_budget = design.get("review_budget", 0)
    if not isinstance(review_budget, int) or isinstance(review_budget, bool) \
            or review_budget < 1:
        raise ConfigurationError("design.review_budget must be a positive integer")
    fraction = design.get("max_candidates_fraction_of_budget", 1 / 3)
    if (
        not isinstance(fraction, (int, float))
        or isinstance(fraction, bool)
        or not math.isfinite(fraction)
        or fraction <= 0
        or fraction > 1 / 3
    ):
        raise ConfigurationError(
            "max_candidates_fraction_of_budget must be in (0, 1/3]"
        )
    try:
        workers = render.get("workers", 1)
        threads = render.get("ffmpeg_threads", 2)
        minimum_ram = render.get("minimum_free_ram_mb", dict(
            MINIMUM_FREE_RAM_MB_BY_TYPE
        ))
        minimum_disk = render.get("minimum_free_disk_gb", 10)
    except (TypeError, ValueError) as error:
        raise ConfigurationError("render resource limits must be numeric") from error
    if any(not isinstance(value, int) or isinstance(value, bool)
           for value in (workers, threads)):
        raise ConfigurationError(
            "render workers and threads must be integers"
        )
    if isinstance(minimum_ram, dict):
        if set(minimum_ram) != {"video", "audio"}:
            raise ConfigurationError(
                "render RAM limits must set both video and audio"
            )
        ram_limits = (
            minimum_ram["video"], minimum_ram["audio"]
        )
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in ram_limits
        ):
            raise ConfigurationError(
                "video and audio RAM limits must be integers"
            )
        video_minimum_ram, audio_minimum_ram = ram_limits
    elif isinstance(minimum_ram, int) and not isinstance(minimum_ram, bool):
        video_minimum_ram = audio_minimum_ram = minimum_ram
    else:
        raise ConfigurationError(
            "minimum_free_ram_mb must be an integer or a video/audio mapping"
        )
    if (
        not isinstance(minimum_disk, (int, float))
        or isinstance(minimum_disk, bool)
        or not math.isfinite(minimum_disk)
    ):
        raise ConfigurationError("minimum disk limit must be finite and numeric")
    if workers != 1:
        raise ConfigurationError("render.workers must be exactly 1")
    if not 1 <= threads <= 2:
        raise ConfigurationError("render.ffmpeg_threads must be between 1 and 2")
    if (
        video_minimum_ram < MINIMUM_FREE_RAM_MB_BY_TYPE["video"]
        or audio_minimum_ram < MINIMUM_FREE_RAM_MB_BY_TYPE["audio"]
        or minimum_disk < 10
    ):
        raise ConfigurationError(
            "render resource minima cannot be lower than {} MB video RAM, "
            "{} MB audio RAM, and 10 GB disk".format(
                MINIMUM_FREE_RAM_MB_BY_TYPE["video"],
                MINIMUM_FREE_RAM_MB_BY_TYPE["audio"],
            )
        )
    clip_defaults = {
        "video_width": 640, "video_height": 360, "frame_rate": 30
    }
    for name, default in clip_defaults.items():
        value = clips.get(name, default)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 1
        ):
            raise ConfigurationError(
                "clips.{} must be a positive integer".format(name)
            )
    return config


def nested(config, *keys, default=None):
    current = config
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current
