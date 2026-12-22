"""Helpers for estimating and safely saving collection sequences."""

import shutil
from pathlib import Path

from bibd_media.memory import assert_render_resources


def high_quality_work_seconds(catalog, candidates):
    sequences = catalog.expand_virtual_sequences(
        candidate["ordered_clip_ids"] for candidate in candidates
    )
    unique_ids = list(dict.fromkeys(
        segment_id for sequence in sequences for segment_id in sequence
    ))
    durations = {
        segment["segment_id"]: segment["duration_seconds"]
        for segment in catalog.get_virtual_segments(unique_ids)
    }
    return sum(durations.values()) + sum(
        durations[segment_id]
        for sequence in sequences for segment_id in sequence
    )


def save_sequence(renderer, candidate, destination, minimum_free_disk_gb, transform=None):
    destination = Path(destination)
    assert_render_resources(
        destination.parent, minimum_ram_mb=0,
        minimum_disk_gb=minimum_free_disk_gb,
    )
    source = renderer.render_candidate(
        candidate["candidate_id"], candidate["ordered_clip_ids"]
    )
    if transform is not None:
        source = transform(source)
    assert_render_resources(
        destination.parent, minimum_ram_mb=0,
        minimum_disk_gb=minimum_free_disk_gb,
    )
    created = False
    complete = False
    try:
        with destination.open("xb") as output:
            created = True
            with Path(source).open("rb") as input_file:
                shutil.copyfileobj(input_file, output)
        complete = True
    except FileExistsError as error:
        raise FileExistsError(
            "Refusing to overwrite an existing file: {}".format(destination)
        ) from error
    finally:
        if created and not complete:
            destination.unlink(missing_ok=True)
    return destination
