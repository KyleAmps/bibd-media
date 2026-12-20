"""Lazy expansion from BIBD blocks to ordered candidate metadata."""

from dataclasses import asdict, dataclass
from typing import Iterable, Iterator, Optional, Sequence, Tuple

from bibd_media.ordering import OrderSpec, generate_orderings


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    block_id: str
    clip_ids: Tuple[str, ...]
    order_mode: str
    group_element: str
    orbit_id: Optional[str]
    is_orbit_representative: bool

    def as_dict(self):
        return asdict(self)


def iter_candidates(
    blocks: Sequence[Sequence[int]],
    clip_ids: Sequence[str],
    order_mode: str = "cyclic",
    subgroup=None,
    orbit_representatives=None,
    directed_orders=None,
    max_candidates: Optional[int] = None,
    allow_exhaustive: bool = False,
    id_prefix: Optional[str] = None,
) -> Iterator[Candidate]:
    """Yield candidate records after enforcing the resolution budget."""
    if not blocks:
        raise ValueError("at least one BIBD block is required")
    block_size = len(blocks[0])
    if block_size > 6:
        raise ValueError("block size must not exceed the audio limit k=6")
    if block_size < 1 or any(len(block) != block_size for block in blocks):
        raise ValueError("all blocks must have the same positive size")
    if any(not isinstance(index, int) or isinstance(index, bool)
           or index < 0 or index >= len(clip_ids)
           for block in blocks for index in block):
        raise ValueError("block treatment index is outside clip_ids")

    orderings = list(generate_orderings(
        block_size,
        mode=order_mode,
        subgroup=subgroup,
        orbit_representatives=orbit_representatives,
        directed_orders=directed_orders,
        allow_exhaustive=allow_exhaustive,
    ))
    resolution = len(blocks) * len(orderings)
    if max_candidates is not None and resolution > max_candidates:
        raise ValueError(
            "design resolves to {} candidates, exceeding limit {} "
            "(b={} blocks, |G|={})".format(
                resolution, max_candidates, len(blocks), len(orderings)
            )
        )

    for block_index, block in enumerate(blocks):
        for order_index, order in enumerate(orderings):
            yield Candidate(
                candidate_id="{}-b{:04d}-o{:04d}".format(
                    id_prefix or "design", block_index, order_index
                ),
                block_id=str(block_index),
                clip_ids=tuple(str(clip_ids[block[position]])
                               for position in order.positions),
                order_mode=order_mode,
                group_element=order.group_element,
                orbit_id=order.orbit_id,
                is_orbit_representative=order.is_orbit_representative,
            )


def candidate_resolution(block_count: int, ordering_count: int) -> int:
    if block_count < 0 or ordering_count < 0:
        raise ValueError("counts must be nonnegative")
    return block_count * ordering_count
