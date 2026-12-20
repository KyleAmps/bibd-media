"""Command-line entry point for the complete local media workflow."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import math
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

from bibd_media import __version__
from bibd_media.bibd import (
    DesignValidationError,
    generate_projective_plane,
    load_block_design,
    validate_blocks,
    validate_parameters,
)
from bibd_media.catalog import Catalog
from bibd_media.compare import (
    ComparisonError,
    create_review_session,
    run_interactive_session,
)
from bibd_media.config import ConfigurationError, load_config, nested
from bibd_media.design import iter_candidates
from bibd_media.ffmpeg import (
    FFmpegError,
    create_clip,
    ensure_ffprobe,
    probe_media,
)
from bibd_media.memory import (
    ResourceGuardError,
    assert_proxy_storage_budget,
    assert_render_resources,
    minimum_free_ram_mb_for_media_type,
    peak_rss_mb,
)
from bibd_media.ordering import (
    OrderingError,
    generate_orderings,
    ordered_pair_coverage,
)
from bibd_media.rating import bradley_terry, elo_ratings
from bibd_media.render import LazyProxyRenderer


DEFAULT_DATABASE = "data/catalog.sqlite"


def _read_json(path):
    with open(path, "r", encoding="utf-8") as source:
        return json.load(source)


def _parser():
    parser = argparse.ArgumentParser(
        prog="bibd-media",
        description="Explore local audio/video sequences with BIBDs.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--config", help="YAML configuration (place before the subcommand)"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="initialize the SQLite catalog")
    init.add_argument("--database")

    parameters = commands.add_parser(
        "check-parameters",
        help="check necessary BIBD conditions (not design existence)",
    )
    parameters.add_argument("--v", type=int, required=True)
    parameters.add_argument("--b", type=int, required=True)
    parameters.add_argument("--k", type=int, required=True)
    parameters.add_argument("--lambda", dest="lam", type=int, required=True)

    blocks = commands.add_parser(
        "validate-blocks", help="validate a JSON block list"
    )
    blocks.add_argument("json_file")

    plane = commands.add_parser(
        "plane", help="construct a validated PG(2,q) block list"
    )
    plane.add_argument("--q", type=int, required=True, choices=(2, 3, 4, 5))

    ingest = commands.add_parser(
        "ingest",
        help="register local media files or recursively scan directories",
    )
    ingest.add_argument("--database")
    ingest.add_argument(
        "--media-type", choices=("auto", "video", "audio"), default="auto"
    )
    ingest.add_argument("paths", nargs="+")

    cut = commands.add_parser(
        "cut", help="cut full-duration clips from ingested sources"
    )
    cut.add_argument("--database")
    cut.add_argument("--media-type", choices=("video", "audio"))
    cut.add_argument("--clip-duration", type=float)
    cut.add_argument("--output-dir")
    cut.add_argument(
        "--source-path",
        action="append",
        help="cut only these registered source paths; may be repeated",
    )

    design = commands.add_parser(
        "design", help="create BIBD support and ordered candidates"
    )
    design.add_argument("--database")
    design.add_argument("--media-type", choices=("video", "audio"),
                        required=True)
    source = design.add_mutually_exclusive_group()
    source.add_argument("--plane-order", type=int, choices=(2, 3, 4, 5))
    source.add_argument("--blocks-json")
    design.add_argument(
        "--ordering-mode",
        choices=(
            "all_permutations", "cyclic", "dihedral",
            "group_orbit", "directed_design",
        ),
    )
    design.add_argument("--review-budget", type=int)
    design.add_argument("--allow-exhaustive", action="store_true")
    design.add_argument(
        "--clip-ids-json",
        help="JSON array selecting and ordering exactly v catalog clip IDs",
    )
    design.add_argument("--subgroup-json")
    design.add_argument("--orbit-representatives-json")
    design.add_argument("--directed-orders-json")

    coverage = commands.add_parser(
        "coverage", help="measure directed ordered-pair coverage"
    )
    coverage.add_argument("--database")
    coverage.add_argument("design_id")

    render = commands.add_parser("render", help="render one candidate lazily")
    render.add_argument("--database")
    render.add_argument("--output-dir")
    render.add_argument("--keep", action="store_true")
    render.add_argument("design_id")
    render.add_argument("candidate_id")

    compare = commands.add_parser(
        "compare", help="schedule, resume, and record blind A/B comparisons"
    )
    compare.add_argument("--database")
    compare.add_argument("--output-dir")
    compare.add_argument("--budget", type=int)
    compare.add_argument("--seed", type=int, default=0)
    compare.add_argument("--session-id")
    compare.add_argument("--keep", action="store_true")
    compare.add_argument("design_id")

    rank = commands.add_parser(
        "rank", help="calculate Bradley-Terry and Elo ratings"
    )
    rank.add_argument("--database")
    rank.add_argument("--bootstrap-samples", type=int, default=200)
    rank.add_argument("--seed", type=int, default=0)
    rank.add_argument("design_id")

    status = commands.add_parser("status", help="summarize the local catalog")
    status.add_argument("--database")
    status.add_argument("--media-type", choices=("video", "audio"))
    return parser


def _database_path(args, config):
    explicit = getattr(args, "database", None)
    return explicit or nested(
        config, "project", "catalog", default=DEFAULT_DATABASE
    )


def _minimum_free_ram_mb(config, media_type):
    configured = nested(
        config, "render", "minimum_free_ram_mb", default=None
    )
    if configured is None:
        return minimum_free_ram_mb_for_media_type(media_type)
    if isinstance(configured, dict):
        return configured[media_type]
    return configured


def _command_init(args, config):
    path = _database_path(args, config)
    Catalog(path)
    return {"database": str(Path(path).resolve()), "initialized": True}


def _expand_ingest_paths(paths):
    expanded = []
    seen = set()
    for raw_path in paths:
        path = Path(raw_path).expanduser()
        if path.is_file():
            candidates = [(path, False)]
        elif path.is_dir():
            candidates = [
                (child, True)
                for child in sorted(
                    path.rglob("*"), key=lambda item: str(item).casefold()
                )
                if child.is_file() and child.name != ".gitkeep"
            ]
            if not candidates:
                raise ValueError(
                    "media directory contains no files: {}".format(path)
                )
        else:
            raise FileNotFoundError(
                "media path does not exist: {}".format(path)
            )
        for candidate, discovered_from_directory in candidates:
            resolved = candidate.resolve()
            key = str(resolved).casefold()
            if key not in seen:
                seen.add(key)
                expanded.append((resolved, discovered_from_directory))
    return expanded


def _iter_ingest_probes(paths):
    """Run at most two ffprobe subprocesses and yield results as they finish."""
    with ThreadPoolExecutor(max_workers=2) as executor:
        source_paths = iter(enumerate(paths))
        pending = {}

        def submit_next():
            try:
                index, item = next(source_paths)
            except StopIteration:
                return False
            future = executor.submit(probe_media, item[0])
            pending[future] = (index, item)
            return True

        for _ in range(2):
            if not submit_next():
                break
        while pending:
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                index, item = pending.pop(future)
                yield index, item, future
                submit_next()


def _command_ingest(args, config):
    ensure_ffprobe()
    catalog = Catalog(_database_path(args, config))
    records = []
    skipped = []
    paths = _expand_ingest_paths(args.paths)
    for index, (path, discovered_from_directory), probe in _iter_ingest_probes(
        paths
    ):
        try:
            metadata = probe.result()
            media_type = (
                metadata["media_type"]
                if args.media_type == "auto"
                else args.media_type
            )
            if media_type == "audio" and not any(
                stream.get("codec_type") == "audio"
                for stream in metadata["streams"]
            ):
                raise FFmpegError(
                    "{} has no audio stream".format(path)
                )
            if media_type == "video" and not any(
                stream.get("codec_type") == "video"
                for stream in metadata["streams"]
            ):
                raise FFmpegError(
                    "{} has no video stream".format(path)
                )
        except FFmpegError as error:
            if not discovered_from_directory:
                raise
            skipped.append((
                index, {"path": str(path), "reason": str(error)}
            ))
            continue
        media_id = catalog.add_media_file(
            metadata["path"], media_type, metadata["duration_seconds"],
            metadata["size_bytes"], metadata["modified_ns"],
            metadata["width"], metadata["height"], metadata["sample_rate"],
            metadata["channels"],
        )
        records.append((index, {
            "media_id": media_id,
            "path": metadata["path"],
            "media_type": media_type,
            "duration_seconds": metadata["duration_seconds"],
            "has_audio": any(
                stream.get("codec_type") == "audio"
                for stream in metadata["streams"]
            ),
        }))
    records = [record for _, record in sorted(records)]
    skipped = [item for _, item in sorted(skipped)]
    if not records:
        detail = "; ".join(
            "{}: {}".format(item["path"], item["reason"])
            for item in skipped[:5]
        )
        raise FFmpegError(
            "no supported media files were found"
            + (": " + detail if detail else "")
        )
    return {
        "discovered": len(records) + len(skipped),
        "ingested": records,
        "skipped": skipped,
    }


def _select_default_treatments(clips, treatment_count):
    ordered = sorted(
        clips,
        key=lambda clip: (
            clip.get("source_path", "").casefold(),
            clip["ordinal"],
            clip["clip_id"],
        ),
    )
    selected = []
    selected_ids = set()
    selected_sources = set()
    for clip in ordered:
        if clip["media_id"] not in selected_sources:
            selected.append(clip)
            selected_ids.add(clip["clip_id"])
            selected_sources.add(clip["media_id"])
            if len(selected) == treatment_count:
                return selected
    for clip in ordered:
        if clip["clip_id"] not in selected_ids:
            selected.append(clip)
            if len(selected) == treatment_count:
                return selected
    raise ValueError(
        "support requires {} treatment clips, but only {} are available; "
        "use a smaller support or cut more clips".format(
            treatment_count, len(clips)
        )
    )


def _command_cut(args, config):
    catalog = Catalog(_database_path(args, config))
    duration = args.clip_duration
    if duration is None:
        duration = nested(
            config, "project", "clip_duration_seconds", default=15
        )
    if duration <= 0:
        raise ValueError("clip duration must be positive")
    output_dir = Path(args.output_dir or nested(
        config, "project", "clips", default="data/clips"
    ))
    output_dir.mkdir(parents=True, exist_ok=True)
    media_files = catalog.list_media_files(args.media_type)
    if args.source_path:
        selected_paths = {
            str(Path(path).expanduser().resolve())
            for path in args.source_path
        }
        registered_paths = {media["path"] for media in media_files}
        missing_paths = selected_paths - registered_paths
        if missing_paths:
            raise ValueError(
                "source paths are not registered for this media type: {}"
                .format(", ".join(sorted(missing_paths)))
            )
        media_files = [
            media for media in media_files
            if media["path"] in selected_paths
        ]
    existing_clips = {
        (clip["media_id"], clip["ordinal"]): clip
        for clip in catalog.list_clips(args.media_type)
    }
    generated = []
    for media in media_files:
        source_stat = Path(media["path"]).stat()
        if (
            source_stat.st_size != media["size_bytes"]
            or source_stat.st_mtime_ns != media["modified_ns"]
        ):
            raise ValueError(
                "source changed since ingest; register it under a new path "
                "to preserve reproducibility: {}".format(media["path"])
            )
        full_clips = int(math.floor(
            (media["duration_seconds"] + 1e-8) / duration
        ))
        if full_clips < 1:
            continue
        for ordinal in range(full_clips):
            start = ordinal * duration
            existing = existing_clips.get((media["media_id"], ordinal))
            if existing and Path(existing["path"]).is_file():
                generated.append({
                    "clip_id": existing["clip_id"],
                    "media_id": media["media_id"],
                    "ordinal": ordinal,
                    "path": existing["path"],
                    "reused": True,
                })
                continue
            assert_render_resources(
                output_dir,
                minimum_ram_mb=_minimum_free_ram_mb(config, media["media_type"]),
                minimum_disk_gb=nested(
                    config, "render", "minimum_free_disk_gb", default=10
                ),
            )
            clip_id = (
                existing["clip_id"] if existing else uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    "bibd-media:{}:{}".format(media["media_id"], ordinal),
                ).hex
            )
            suffix = ".mp4" if media["media_type"] == "video" else ".m4a"
            clip_path = (
                Path(existing["path"]) if existing
                else output_dir / (clip_id + suffix)
            )
            create_clip(
                media["path"], clip_path, start, duration, media["media_type"],
                threads=nested(config, "render", "ffmpeg_threads", default=2),
                video_has_audio=media["channels"] is not None,
                width=nested(
                    config, "clips", "video_width",
                    default=nested(config, "render", "video", "clip_width",
                                   default=640),
                ),
                height=nested(
                    config, "clips", "video_height",
                    default=nested(config, "render", "video", "clip_height",
                                   default=360),
                ),
                frame_rate=nested(config, "clips", "frame_rate", default=30),
            )
            if existing:
                catalog.update_clip_file(
                    clip_id, clip_path, clip_path.stat().st_size
                )
            else:
                clip_id = catalog.add_clip(
                    media["media_id"], ordinal, start, duration, clip_path,
                    media["media_type"], clip_path.stat().st_size, clip_id,
                )
            generated.append({
                "clip_id": clip_id,
                "media_id": media["media_id"],
                "ordinal": ordinal,
                "path": str(clip_path.resolve()),
                "reused": False,
            })
    return {
        "clip_duration_seconds": duration,
        "clips": generated,
        "peak_rss_mb": peak_rss_mb(),
    }


def _ordering_inputs(args):
    return {
        "subgroup": _read_json(args.subgroup_json)
        if args.subgroup_json else None,
        "orbit_representatives": _read_json(args.orbit_representatives_json)
        if args.orbit_representatives_json else None,
        "directed_orders": _read_json(args.directed_orders_json)
        if args.directed_orders_json else None,
    }


def _command_design(args, config):
    catalog = Catalog(_database_path(args, config))
    if args.plane_order is not None:
        design_data = generate_projective_plane(args.plane_order)
        parameters = design_data["parameters"]
        blocks = design_data["blocks"]
        v, k, lam = parameters["v"], parameters["k"], parameters["lambda"]
    elif args.blocks_json:
        v, k, lam, blocks = load_block_design(args.blocks_json)
        parameters = {
            "v": v, "b": len(blocks), "r": validate_parameters(
                v, len(blocks), k, lam
            ), "k": k, "lambda": lam,
        }
    else:
        support = nested(config, "design", "support", default={})
        if support.get("type") == "projective_plane" and support.get("order"):
            design_data = generate_projective_plane(support["order"])
            parameters = design_data["parameters"]
            blocks = design_data["blocks"]
            v, k, lam = (
                parameters["v"], parameters["k"], parameters["lambda"]
            )
        else:
            raise ValueError(
                "specify --plane-order, --blocks-json, or a projective-plane "
                "support in the YAML config"
            )
    validation = validate_blocks(v, k, lam, blocks)
    if args.media_type == "video" and k > 5:
        raise ValueError("video block size is limited to k<=5")
    if args.media_type == "audio" and k > 6:
        raise ValueError("audio block size is limited to k<=6")

    ordering_mode = args.ordering_mode or nested(
        config, "design", "ordering", "mode", default="cyclic"
    )
    review_budget = args.review_budget
    if review_budget is None:
        review_budget = nested(
            config, "design", "review_budget", default=None
        )
    if not isinstance(review_budget, int) or review_budget < 1:
        raise ValueError("a positive --review-budget or YAML budget is required")
    allow_exhaustive = args.allow_exhaustive or nested(
        config, "design", "ordering", "allow_exhaustive", default=False
    )
    ordering_options = _ordering_inputs(args)
    ordering_count = sum(1 for _ in generate_orderings(
        k,
        mode=ordering_mode,
        allow_exhaustive=allow_exhaustive,
        **ordering_options
    ))
    resolution = len(blocks) * ordering_count
    candidate_fraction = nested(
        config, "design", "max_candidates_fraction_of_budget", default=1 / 3
    )
    max_candidates = math.floor(review_budget * candidate_fraction)
    if resolution > max_candidates:
        raise ValueError(
            "candidate resolution {} exceeds the review-budget limit {} "
            "({:.3f} of R)".format(
                resolution, max_candidates, candidate_fraction
            )
        )

    available_clips = catalog.list_clips(args.media_type)
    if args.clip_ids_json:
        selected_clip_ids = _read_json(args.clip_ids_json)
        if (
            not isinstance(selected_clip_ids, list)
            or len(selected_clip_ids) != v
            or any(not isinstance(clip_id, str)
                   for clip_id in selected_clip_ids)
            or len(set(selected_clip_ids)) != v
        ):
            raise ValueError(
                "--clip-ids-json must be an array of exactly {} unique "
                "string IDs".format(v)
            )
        clip_by_id = {
            clip["clip_id"]: clip for clip in available_clips
        }
        missing = set(selected_clip_ids) - set(clip_by_id)
        if missing:
            raise ValueError(
                "unknown or wrong-media clip IDs: {}".format(
                    ", ".join(sorted(missing))
                )
            )
        clips = [clip_by_id[clip_id] for clip_id in selected_clip_ids]
    else:
        clips = _select_default_treatments(available_clips, v)
    clip_ids = [clip["clip_id"] for clip in clips]
    duration_by_id = {
        clip["clip_id"]: clip["duration_seconds"] for clip in clips
    }
    longest_candidate = max(
        sum(duration_by_id[clip_ids[treatment]] for treatment in block)
        for block in blocks
    )
    storage_estimate = assert_proxy_storage_budget(
        nested(config, "project", "proxies", default="data/proxies"),
        resolution, args.media_type, longest_candidate,
    )
    design_id = uuid.uuid4().hex
    def candidate_stream():
        return iter_candidates(
            blocks,
            clip_ids,
            order_mode=ordering_mode,
            max_candidates=max_candidates,
            allow_exhaustive=allow_exhaustive,
            id_prefix=design_id,
            **ordering_options
        )

    coverage = ordered_pair_coverage(
        candidate.clip_ids for candidate in candidate_stream()
    )
    design_id = catalog.create_design(
        args.media_type, parameters, ordering_mode, resolution,
        review_budget, blocks, candidate_stream(), design_id=design_id,
        treatment_clip_ids=clip_ids,
    )
    return {
        "design_id": design_id,
        "parameters": validation["parameters"],
        "order_mode": ordering_mode,
        "resolution": resolution,
        "review_budget": review_budget,
        "selected_clip_ids": clip_ids,
        "proxy_storage_estimate": storage_estimate,
        "ordered_pair_coverage": {
            "coverage": coverage["coverage"],
            "directed_pair_count": coverage["directed_pair_count"],
            "directed_pair_total": coverage["directed_pair_total"],
            "reverse_balanced": coverage["reverse_balanced"],
            "min_exposure": coverage["min_exposure"],
            "max_exposure": coverage["max_exposure"],
        },
    }


def _command_coverage(args, config):
    catalog = Catalog(_database_path(args, config))
    candidates = catalog.list_candidates(args.design_id)
    result = ordered_pair_coverage(
        candidate["ordered_clip_ids"] for candidate in candidates
    )
    return result


def _renderer(args, config, media_type, output_dir):
    return LazyProxyRenderer(
        output_dir=output_dir,
        media_type=media_type,
        width=nested(config, "render", media_type, "width", default=640),
        height=nested(config, "render", media_type, "height", default=360),
        workers=nested(config, "render", "workers", default=1),
        threads=nested(config, "render", "ffmpeg_threads", default=2),
        keep=getattr(args, "keep", False) or nested(
            config, "render", "keep_after_judging", default=False
        ),
        minimum_free_ram_mb=_minimum_free_ram_mb(config, media_type),
        minimum_free_disk_gb=nested(
            config, "render", "minimum_free_disk_gb", default=10
        ),
    )


def _candidate_paths(catalog, candidate):
    paths = catalog.clip_paths(candidate["ordered_clip_ids"])
    return [paths[clip_id] for clip_id in candidate["ordered_clip_ids"]]


def _command_render(args, config):
    catalog = Catalog(_database_path(args, config))
    design = catalog.get_design(args.design_id)
    candidate = next(
        (
            item for item in catalog.list_candidates(args.design_id)
            if item["candidate_id"] == args.candidate_id
        ),
        None,
    )
    if candidate is None:
        raise KeyError("unknown candidate id: {}".format(args.candidate_id))
    output_dir = args.output_dir or nested(
        config, "project", "proxies", default="data/proxies"
    )
    renderer = _renderer(args, config, design["media_type"], output_dir)
    proxy = renderer.render(
        candidate["candidate_id"], _candidate_paths(catalog, candidate)
    )
    catalog.update_candidate_status(candidate["candidate_id"], "rendered")
    return {
        "candidate_id": candidate["candidate_id"],
        "proxy": str(proxy),
        "kept": renderer.keep,
        "peak_rss_mb": peak_rss_mb(),
    }


def _command_compare(args, config):
    catalog = Catalog(_database_path(args, config))
    design = catalog.get_design(args.design_id)
    if args.session_id:
        session_id = args.session_id
    else:
        budget = args.budget
        if budget is None:
            budget = design["review_budget"]
        session_id = create_review_session(
            catalog, args.design_id, budget, args.seed
        )
    session = catalog.get_comparison_session(session_id)
    if session["design_id"] != args.design_id:
        raise ValueError("comparison session belongs to a different design")
    output_dir = args.output_dir or str(
        Path(nested(config, "project", "proxies", default="data/proxies"))
        / ("session-" + session_id)
    )
    renderer = _renderer(args, config, design["media_type"], output_dir)
    result = run_interactive_session(catalog, session_id, renderer)
    result["design_id"] = args.design_id
    return result


def _command_rank(args, config):
    catalog = Catalog(_database_path(args, config))
    candidates = catalog.list_candidates(args.design_id)
    candidate_ids = [candidate["candidate_id"] for candidate in candidates]
    comparisons = catalog.get_completed_comparisons(args.design_id)
    bt = bradley_terry(
        candidate_ids, comparisons,
        bootstrap_samples=args.bootstrap_samples, seed=args.seed,
    )
    elo = elo_ratings(candidate_ids, comparisons)
    catalog.save_ratings(args.design_id, "bradley_terry", bt)
    catalog.save_ratings(args.design_id, "elo", elo)
    ordered = sorted(
        candidate_ids, key=lambda candidate_id: bt[candidate_id]["rating"],
        reverse=True,
    )
    return {
        "design_id": args.design_id,
        "completed_comparisons": len(comparisons),
        "primary": "bradley_terry",
        "secondary": "elo",
        "rankings": [
            {
                "candidate_id": candidate_id,
                "bradley_terry": bt[candidate_id],
                "elo": elo[candidate_id]["rating"],
            }
            for candidate_id in ordered
        ],
    }


def _command_status(args, config):
    catalog = Catalog(_database_path(args, config))
    media_files = catalog.list_media_files(args.media_type)
    clips = catalog.list_clips(args.media_type)
    return {
        "media_files": len(media_files),
        "clips": len(clips),
        "database": str(catalog.path.resolve()),
    }


def _dispatch(args, config):
    if args.command == "init":
        return _command_init(args, config)
    if args.command == "check-parameters":
        r = validate_parameters(args.v, args.b, args.k, args.lam)
        return {
            "parameters": {
                "v": args.v, "b": args.b, "r": r, "k": args.k,
                "lambda": args.lam,
            },
            "necessary_conditions_pass": True,
            "design_existence_proven": False,
        }
    if args.command == "validate-blocks":
        v, k, lam, blocks = load_block_design(args.json_file)
        return validate_blocks(v, k, lam, blocks)
    if args.command == "plane":
        plane = generate_projective_plane(args.q)
        return {
            "parameters": plane["parameters"],
            "blocks": plane["blocks"],
        }
    if args.command == "ingest":
        return _command_ingest(args, config)
    if args.command == "cut":
        return _command_cut(args, config)
    if args.command == "design":
        return _command_design(args, config)
    if args.command == "coverage":
        return _command_coverage(args, config)
    if args.command == "render":
        return _command_render(args, config)
    if args.command == "compare":
        return _command_compare(args, config)
    if args.command == "rank":
        return _command_rank(args, config)
    if args.command == "status":
        return _command_status(args, config)
    raise ValueError("unsupported command: {}".format(args.command))


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config) if args.config else {}
        result = _dispatch(args, config)
        print(json.dumps(result, indent=2))
        return 0
    except (
        ConfigurationError, ComparisonError, DesignValidationError,
        FFmpegError, KeyError, OSError, OrderingError, ResourceGuardError,
        RuntimeError, sqlite3.Error, subprocess.SubprocessError, ValueError,
        json.JSONDecodeError,
    ) as error:
        print("error: {}".format(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
