"""SQLite catalog for source media, clips, designs, comparisons, and ratings."""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterable, Optional, Sequence


_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_files (
    media_id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'audio')),
    duration_seconds REAL NOT NULL CHECK (duration_seconds >= 0),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    modified_ns INTEGER NOT NULL,
    width INTEGER,
    height INTEGER,
    sample_rate INTEGER,
    channels INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS beat_grid_plans (
    plan_id TEXT PRIMARY KEY,
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'audio')),
    bpm REAL NOT NULL CHECK (bpm > 0),
    subdivisions_per_beat INTEGER NOT NULL CHECK (
        subdivisions_per_beat IN (1, 2, 4, 8)
    ),
    units_per_segment INTEGER NOT NULL CHECK (
        units_per_segment BETWEEN 1 AND 64
    ),
    beats_per_bar INTEGER NOT NULL DEFAULT 4 CHECK (beats_per_bar > 0),
    segment_duration_seconds REAL NOT NULL CHECK (
        segment_duration_seconds >= 0.25
    ),
    offset_seconds REAL NOT NULL CHECK (offset_seconds >= 0),
    detected_media_id TEXT REFERENCES media_files(media_id),
    detected_bpm REAL,
    detection_score REAL,
    bpm_confirmed INTEGER NOT NULL CHECK (bpm_confirmed IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS beat_grid_sources (
    plan_id TEXT NOT NULL REFERENCES beat_grid_plans(plan_id)
        ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_files(media_id),
    available_segments INTEGER NOT NULL CHECK (available_segments >= 0),
    selected_ordinals_json TEXT NOT NULL,
    PRIMARY KEY(plan_id, media_id)
);
CREATE TABLE IF NOT EXISTS virtual_segments (
    segment_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES beat_grid_plans(plan_id)
        ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_files(media_id),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    start_seconds REAL NOT NULL CHECK (start_seconds >= 0),
    duration_seconds REAL NOT NULL CHECK (duration_seconds > 0),
    UNIQUE(plan_id, media_id, ordinal)
);
CREATE TABLE IF NOT EXISTS clips (
    clip_id TEXT PRIMARY KEY,
    media_id TEXT NOT NULL REFERENCES media_files(media_id),
    ordinal INTEGER NOT NULL,
    start_seconds REAL NOT NULL CHECK (start_seconds >= 0),
    duration_seconds REAL NOT NULL CHECK (duration_seconds > 0),
    path TEXT NOT NULL UNIQUE,
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'audio')),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(media_id, ordinal)
);
CREATE TABLE IF NOT EXISTS designs (
    design_id TEXT PRIMARY KEY,
    media_type TEXT NOT NULL CHECK (media_type IN ('video', 'audio')),
    v INTEGER NOT NULL,
    b INTEGER NOT NULL,
    r INTEGER NOT NULL,
    k INTEGER NOT NULL,
    lambda INTEGER NOT NULL,
    treatment_clip_ids_json TEXT NOT NULL,
    order_mode TEXT NOT NULL,
    resolution INTEGER NOT NULL,
    review_budget INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS design_segment_plans (
    design_id TEXT PRIMARY KEY REFERENCES designs(design_id)
        ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES beat_grid_plans(plan_id)
);
CREATE TABLE IF NOT EXISTS blocks (
    block_id TEXT PRIMARY KEY,
    design_id TEXT NOT NULL REFERENCES designs(design_id) ON DELETE CASCADE,
    block_index INTEGER NOT NULL,
    treatment_ids_json TEXT NOT NULL,
    UNIQUE(design_id, block_index)
);
CREATE TABLE IF NOT EXISTS candidates (
    candidate_id TEXT PRIMARY KEY,
    design_id TEXT NOT NULL REFERENCES designs(design_id) ON DELETE CASCADE,
    block_id TEXT NOT NULL REFERENCES blocks(block_id),
    ordered_clip_ids_json TEXT NOT NULL,
    order_mode TEXT NOT NULL,
    group_element TEXT NOT NULL,
    orbit_id TEXT,
    is_orbit_representative INTEGER NOT NULL CHECK (
        is_orbit_representative IN (0, 1)
    ),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'rendered', 'judged')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS candidate_judgments (
    candidate_id TEXT PRIMARY KEY REFERENCES candidates(candidate_id)
        ON DELETE CASCADE,
    outcome TEXT NOT NULL CHECK (outcome = 'good'),
    reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sequence_treatments (
    treatment_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES beat_grid_plans(plan_id),
    source_design_id TEXT NOT NULL REFERENCES designs(design_id),
    source_candidate_id TEXT REFERENCES candidates(candidate_id),
    ordered_children_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS comparison_sessions (
    session_id TEXT PRIMARY KEY,
    design_id TEXT NOT NULL REFERENCES designs(design_id),
    review_budget INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS comparisons (
    comparison_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES comparison_sessions(session_id)
        ON DELETE CASCADE,
    candidate_a TEXT NOT NULL REFERENCES candidates(candidate_id),
    candidate_b TEXT NOT NULL REFERENCES candidates(candidate_id),
    outcome TEXT CHECK (outcome IN ('a', 'b', 'tie')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TEXT,
    CHECK (candidate_a <> candidate_b)
);
CREATE TABLE IF NOT EXISTS ratings (
    design_id TEXT NOT NULL REFERENCES designs(design_id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
    method TEXT NOT NULL CHECK (method IN ('bradley_terry', 'elo')),
    rating REAL NOT NULL,
    lower_bound REAL,
    upper_bound REAL,
    comparison_count INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(design_id, candidate_id, method)
);
CREATE INDEX IF NOT EXISTS idx_clips_media ON clips(media_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_virtual_segments_plan
    ON virtual_segments(plan_id, media_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_candidates_design ON candidates(design_id);
CREATE INDEX IF NOT EXISTS idx_sequence_treatments_plan
    ON sequence_treatments(plan_id);
CREATE INDEX IF NOT EXISTS idx_comparisons_session ON comparisons(session_id);
"""


class Catalog:
    """Small SQLite repository; source paths are recorded, never modified."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(str(self.path), timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        with self.connection() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            connection.executescript(_SCHEMA)
            connection.execute("BEGIN")
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(beat_grid_plans)"
                )
            }
            if "beats_per_bar" not in columns:
                connection.execute(
                    "ALTER TABLE beat_grid_plans ADD COLUMN "
                    "beats_per_bar INTEGER NOT NULL DEFAULT 4 "
                    "CHECK (beats_per_bar > 0)"
                )
            if version < 7:
                connection.execute(
                    """CREATE TABLE virtual_segments_v7 (
                        segment_id TEXT PRIMARY KEY,
                        plan_id TEXT NOT NULL REFERENCES beat_grid_plans(plan_id)
                            ON DELETE CASCADE,
                        media_id TEXT NOT NULL REFERENCES media_files(media_id),
                        ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
                        start_seconds REAL NOT NULL CHECK (start_seconds >= 0),
                        duration_seconds REAL NOT NULL CHECK (duration_seconds > 0),
                        UNIQUE(plan_id, media_id, ordinal)
                    )"""
                )
                connection.execute(
                    "INSERT INTO virtual_segments_v7 "
                    "SELECT * FROM virtual_segments"
                )
                connection.execute("DROP TABLE virtual_segments")
                connection.execute(
                    "ALTER TABLE virtual_segments_v7 RENAME TO virtual_segments"
                )
                connection.execute(
                    "CREATE INDEX idx_virtual_segments_plan "
                    "ON virtual_segments(plan_id, media_id, ordinal)"
                )
            connection.execute("PRAGMA user_version = 7")

    def add_media_file(
        self, path, media_type, duration_seconds, size_bytes, modified_ns,
        width=None, height=None, sample_rate=None, channels=None,
        media_id=None,
    ):
        resolved_path = str(Path(path).resolve())
        with self.connection() as connection:
            existing = connection.execute(
                "SELECT * FROM media_files WHERE path = ?", (resolved_path,)
            ).fetchone()
            if existing is not None:
                unchanged = (
                    existing["media_type"] == media_type
                    and existing["duration_seconds"] == float(duration_seconds)
                    and existing["size_bytes"] == int(size_bytes)
                    and existing["modified_ns"] == int(modified_ns)
                    and existing["width"] == width
                    and existing["height"] == height
                    and existing["sample_rate"] == sample_rate
                    and existing["channels"] == channels
                )
                if not unchanged:
                    raise ValueError(
                        "registered source changed; use a new source path "
                        "to preserve reproducibility: {}".format(resolved_path)
                    )
                return existing["media_id"]
            media_id = media_id or uuid.uuid4().hex
            connection.execute(
                """INSERT INTO media_files
                   (media_id, path, media_type, duration_seconds, size_bytes,
                    modified_ns, width, height, sample_rate, channels)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    media_id, resolved_path, media_type,
                    float(duration_seconds), int(size_bytes), int(modified_ns),
                    width, height, sample_rate, channels,
                ),
            )
        return media_id

    def list_media_files(self, media_type=None):
        query = "SELECT * FROM media_files"
        parameters = ()
        if media_type is not None:
            query += " WHERE media_type = ?"
            parameters = (media_type,)
        query += " ORDER BY created_at, media_id"
        with self.connection() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def get_media_file(self, media_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM media_files WHERE media_id = ?", (media_id,)
            ).fetchone()
        if row is None:
            raise KeyError("unknown media id: {}".format(media_id))
        return dict(row)

    def create_beat_grid_plan(
        self,
        media_type,
        bpm,
        subdivisions_per_beat,
        units_per_segment,
        segment_duration_seconds,
        offset_seconds,
        sources,
        segments,
        detected_media_id=None,
        detected_bpm=None,
        detection_score=None,
        bpm_confirmed=True,
        plan_id=None,
        beats_per_bar=4,
    ):
        plan_id = plan_id or uuid.uuid4().hex
        with self.connection() as connection:
            registered = {
                row["media_id"]: row["media_type"]
                for row in connection.execute(
                    "SELECT media_id, media_type FROM media_files"
                )
            }
            if any(
                source["media_id"] not in registered
                or registered[source["media_id"]] != media_type
                for source in sources
            ):
                raise ValueError(
                    "every beat-grid source must be registered with the "
                    "selected media type"
                )
            if (
                detected_media_id is not None
                and detected_media_id not in registered
            ):
                raise KeyError(
                    "unknown BPM detection source: {}".format(
                        detected_media_id
                    )
                )
            connection.execute(
                """INSERT INTO beat_grid_plans
                   (plan_id, media_type, bpm, subdivisions_per_beat,
                    units_per_segment, beats_per_bar, segment_duration_seconds,
                    offset_seconds, detected_media_id, detected_bpm,
                    detection_score, bpm_confirmed)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    plan_id, media_type, float(bpm),
                    subdivisions_per_beat, units_per_segment, beats_per_bar,
                    float(segment_duration_seconds), float(offset_seconds),
                    detected_media_id, detected_bpm, detection_score,
                    int(bpm_confirmed),
                ),
            )
            for source in sources:
                connection.execute(
                    """INSERT INTO beat_grid_sources
                       (plan_id, media_id, available_segments,
                        selected_ordinals_json)
                       VALUES (?, ?, ?, ?)""",
                    (
                        plan_id, source["media_id"],
                        source["available_segments"],
                        json.dumps(source["selected_ordinals"]),
                    ),
                )
            for segment in segments:
                connection.execute(
                    """INSERT INTO virtual_segments
                       (segment_id, plan_id, media_id, ordinal,
                        start_seconds, duration_seconds)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        segment["segment_id"], plan_id, segment["media_id"],
                        segment["ordinal"], segment["start_seconds"],
                        segment["duration_seconds"],
                    ),
                )
        return plan_id

    def get_beat_grid_plan(self, plan_id):
        with self.connection() as connection:
            plan = connection.execute(
                "SELECT * FROM beat_grid_plans WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            if plan is None:
                raise KeyError("unknown beat-grid plan: {}".format(plan_id))
            sources = connection.execute(
                """SELECT beat_grid_sources.*, media_files.path,
                          media_files.duration_seconds AS source_duration
                   FROM beat_grid_sources
                   JOIN media_files USING(media_id)
                   WHERE plan_id = ? ORDER BY media_files.path COLLATE NOCASE""",
                (plan_id,),
            ).fetchall()
            segments = connection.execute(
                """SELECT virtual_segments.*, media_files.path,
                          media_files.channels
                   FROM virtual_segments
                   JOIN media_files USING(media_id)
                   WHERE plan_id = ?
                   ORDER BY media_files.path COLLATE NOCASE, ordinal""",
                (plan_id,),
            ).fetchall()
        return {
            "plan": dict(plan),
            "sources": [
                dict(
                    row,
                    selected_ordinals=json.loads(
                        row["selected_ordinals_json"]
                    ),
                )
                for row in sources
            ],
            "segments": [dict(row) for row in segments],
        }

    def get_virtual_segments(self, segment_ids):
        if not segment_ids:
            return []
        placeholders = ",".join("?" for _ in segment_ids)
        with self.connection() as connection:
            rows = connection.execute(
                """SELECT virtual_segments.*, media_files.path,
                          media_files.channels, media_files.size_bytes,
                          media_files.modified_ns, beat_grid_plans.media_type
                   FROM virtual_segments
                   JOIN media_files USING(media_id)
                   JOIN beat_grid_plans USING(plan_id)
                   WHERE segment_id IN ({})""".format(placeholders),
                tuple(segment_ids),
            )
            found = {row["segment_id"]: dict(row) for row in rows}
        missing = set(segment_ids) - set(found)
        if missing:
            raise KeyError(
                "unknown virtual segment IDs: {}".format(
                    ", ".join(sorted(missing))
                )
            )
        return [found[segment_id] for segment_id in segment_ids]

    def create_sequence_treatments(self, plan_id, treatments):
        """Persist ordered parent sequences as treatments for a later BIBD."""
        child_sequences = [
            treatment["ordered_children"] for treatment in treatments
        ]
        if any(not children for children in child_sequences):
            raise ValueError("a sequence treatment must contain children")
        if child_sequences:
            self.expand_virtual_sequences(
                child_sequences, plan_id=plan_id
            )

        with self.connection() as connection:
            plan = connection.execute(
                "SELECT plan_id FROM beat_grid_plans WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            if plan is None:
                raise KeyError("unknown beat-grid plan: {}".format(plan_id))
            for treatment in treatments:
                source_design_id = treatment["source_design_id"]
                design = connection.execute(
                    """SELECT designs.design_id
                       FROM designs
                       JOIN design_segment_plans USING(design_id)
                       WHERE designs.design_id = ? AND plan_id = ?""",
                    (source_design_id, plan_id),
                ).fetchone()
                if design is None:
                    raise KeyError(
                        "source design does not belong to plan: {}".format(
                            source_design_id
                        )
                    )
                source_candidate_id = treatment.get("source_candidate_id")
                if source_candidate_id is not None:
                    candidate = connection.execute(
                        """SELECT design_id, ordered_clip_ids_json
                           FROM candidates WHERE candidate_id = ?""",
                        (source_candidate_id,),
                    ).fetchone()
                    if candidate is None:
                        raise KeyError(
                            "unknown source candidate: {}".format(
                                source_candidate_id
                            )
                        )
                    if candidate["design_id"] != source_design_id:
                        raise ValueError(
                            "source candidate does not belong to source design"
                        )
                    if json.loads(candidate["ordered_clip_ids_json"]) != list(
                        treatment["ordered_children"]
                    ):
                        raise ValueError(
                            "sequence treatment children must preserve the "
                            "source candidate's order"
                        )
                connection.execute(
                    """INSERT INTO sequence_treatments
                       (treatment_id, plan_id, source_design_id,
                        source_candidate_id, ordered_children_json)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        treatment["treatment_id"],
                        plan_id,
                        source_design_id,
                        source_candidate_id,
                        json.dumps(list(treatment["ordered_children"])),
                    ),
                )
        return [item["treatment_id"] for item in treatments]

    def expand_virtual_treatments(self, treatment_ids, plan_id=None):
        """Expand hierarchical sequence treatments to source segment IDs."""
        return self.expand_virtual_sequences(
            [treatment_ids], plan_id=plan_id
        )[0]

    def expand_virtual_sequences(self, sequences, plan_id=None):
        """Expand many ordered treatments with one catalog lookup."""
        sequences = list(sequences)
        if not sequences:
            return []
        all_treatment_ids = list(dict.fromkeys(
            treatment_id
            for sequence in sequences
            for treatment_id in sequence
        ))
        if not all_treatment_ids:
            return [[] for _ in sequences]
        with self.connection() as connection:
            if plan_id is None:
                plan_rows = connection.execute(
                    """SELECT plan_id FROM virtual_segments
                       WHERE segment_id = ?
                       UNION
                       SELECT plan_id FROM sequence_treatments
                       WHERE treatment_id = ?""",
                    (all_treatment_ids[0], all_treatment_ids[0]),
                ).fetchall()
                plan_ids = {row["plan_id"] for row in plan_rows}
                if len(plan_ids) != 1:
                    raise ValueError(
                        "all sequence treatments must belong to one plan"
                    )
                plan_id = next(iter(plan_ids))
            segments = {
                row["segment_id"]
                for row in connection.execute(
                    """SELECT segment_id FROM virtual_segments
                       WHERE plan_id = ?""",
                    (plan_id,),
                )
            }
            children_by_treatment = {
                row["treatment_id"]: json.loads(
                    row["ordered_children_json"]
                )
                for row in connection.execute(
                    """SELECT treatment_id, ordered_children_json
                       FROM sequence_treatments WHERE plan_id = ?""",
                    (plan_id,),
                )
            }

        def expand(treatment_id, ancestors):
            if treatment_id in segments:
                return [treatment_id]
            if treatment_id in ancestors:
                raise ValueError("sequence treatments contain a cycle")
            children = children_by_treatment.get(treatment_id)
            if children is None:
                raise KeyError(
                    "unknown virtual or sequence treatment: {}".format(
                        treatment_id
                    )
                )
            next_ancestors = ancestors | {treatment_id}
            expanded = []
            for child_id in children:
                expanded.extend(expand(child_id, next_ancestors))
            return expanded

        expanded_sequences = []
        for sequence in sequences:
            expanded = []
            for treatment_id in sequence:
                expanded.extend(expand(treatment_id, set()))
            expanded_sequences.append(expanded)
        return expanded_sequences

    def add_clip(
        self, media_id, ordinal, start_seconds, duration_seconds, path,
        media_type, size_bytes, clip_id=None,
    ):
        clip_id = clip_id or uuid.uuid4().hex
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO clips
                   (clip_id, media_id, ordinal, start_seconds,
                    duration_seconds, path, media_type, size_bytes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    clip_id, media_id, int(ordinal), float(start_seconds),
                    float(duration_seconds), str(Path(path).resolve()),
                    media_type, int(size_bytes),
                ),
            )
        return clip_id

    def update_clip_file(self, clip_id, path, size_bytes):
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE clips SET path = ?, size_bytes = ? WHERE clip_id = ?",
                (str(Path(path).resolve()), int(size_bytes), clip_id),
            )
            if cursor.rowcount != 1:
                raise KeyError("unknown clip id: {}".format(clip_id))

    def list_clips(self, media_type=None):
        query = """SELECT clips.*, media_files.path AS source_path
                   FROM clips JOIN media_files USING(media_id)"""
        parameters = ()
        if media_type is not None:
            query += " WHERE clips.media_type = ?"
            parameters = (media_type,)
        query += " ORDER BY media_id, ordinal"
        with self.connection() as connection:
            return [dict(row) for row in connection.execute(query, parameters)]

    def create_design(
        self, media_type, parameters, order_mode, resolution, review_budget,
        blocks, candidates, design_id=None, treatment_clip_ids=None,
    ):
        if (
            treatment_clip_ids is None
            or len(treatment_clip_ids) != parameters["v"]
            or any(not isinstance(clip_id, str)
                   for clip_id in treatment_clip_ids)
            or len(set(treatment_clip_ids)) != parameters["v"]
        ):
            raise ValueError(
                "one unique ordered string clip ID is required per treatment"
            )
        design_id = design_id or uuid.uuid4().hex
        with self.connection() as connection:
            placeholders = ",".join("?" for _ in treatment_clip_ids)
            registered_clips = connection.execute(
                """SELECT clip_id, media_type FROM clips
                   WHERE clip_id IN ({})""".format(placeholders),
                tuple(treatment_clip_ids),
            ).fetchall()
            if len(registered_clips) != len(treatment_clip_ids):
                raise ValueError(
                    "every treatment clip must exist in the SQLite catalog"
                )
            if any(row["media_type"] != media_type for row in registered_clips):
                raise ValueError("treatment clips must match design media_type")
            connection.execute(
                """INSERT INTO designs
                   (design_id, media_type, v, b, r, k, lambda,
                    treatment_clip_ids_json, order_mode, resolution,
                    review_budget)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    design_id, media_type, parameters["v"], parameters["b"],
                    parameters["r"], parameters["k"], parameters["lambda"],
                    json.dumps(list(treatment_clip_ids)), order_mode,
                    resolution, review_budget,
                ),
            )
            block_ids = []
            for block_index, block in enumerate(blocks):
                block_id = "{}:{}".format(design_id, block_index)
                block_ids.append(block_id)
                connection.execute(
                    """INSERT INTO blocks
                       (block_id, design_id, block_index, treatment_ids_json)
                       VALUES (?, ?, ?, ?)""",
                    (
                        block_id, design_id, block_index,
                        json.dumps(list(block)),
                    ),
                )
            for candidate in candidates:
                block_index = int(candidate.block_id)
                connection.execute(
                    """INSERT INTO candidates
                       (candidate_id, design_id, block_id,
                        ordered_clip_ids_json, order_mode, group_element,
                        orbit_id, is_orbit_representative)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        candidate.candidate_id, design_id,
                        block_ids[block_index],
                        json.dumps(list(candidate.clip_ids)),
                        candidate.order_mode, candidate.group_element,
                        candidate.orbit_id,
                        int(candidate.is_orbit_representative),
                    ),
                )
        return design_id

    def create_virtual_design(
        self,
        media_type,
        parameters,
        order_mode,
        resolution,
        review_budget,
        blocks,
        candidates,
        plan_id,
        treatment_segment_ids,
        design_id=None,
    ):
        if (
            treatment_segment_ids is None
            or len(treatment_segment_ids) != parameters["v"]
            or any(not isinstance(segment_id, str)
                   for segment_id in treatment_segment_ids)
            or len(set(treatment_segment_ids)) != parameters["v"]
        ):
            raise ValueError(
                "one unique ordered string segment ID is required per "
                "treatment"
            )
        design_id = design_id or uuid.uuid4().hex
        placeholders = ",".join("?" for _ in treatment_segment_ids)
        with self.connection() as connection:
            plan = connection.execute(
                """SELECT media_type FROM beat_grid_plans
                   WHERE plan_id = ?""",
                (plan_id,),
            ).fetchone()
            if plan is None:
                raise KeyError("unknown beat-grid plan: {}".format(plan_id))
            if plan["media_type"] != media_type:
                raise ValueError("plan media_type does not match design")
            segment_ids = {
                row["segment_id"]
                for row in connection.execute(
                    """SELECT segment_id FROM virtual_segments
                       WHERE segment_id IN ({}) AND plan_id = ?""".format(
                        placeholders
                    ),
                    tuple(treatment_segment_ids) + (plan_id,),
                )
            }
            sequence_ids = {
                row["treatment_id"]
                for row in connection.execute(
                    """SELECT treatment_id FROM sequence_treatments
                       WHERE treatment_id IN ({}) AND plan_id = ?""".format(
                        placeholders
                    ),
                    tuple(treatment_segment_ids) + (plan_id,),
                )
            }
            if len(segment_ids | sequence_ids) != len(treatment_segment_ids):
                raise ValueError(
                    "every treatment must be a segment or sequence from the "
                    "selected plan"
                )
            connection.execute(
                """INSERT INTO designs
                   (design_id, media_type, v, b, r, k, lambda,
                    treatment_clip_ids_json, order_mode, resolution,
                    review_budget)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    design_id, media_type, parameters["v"], parameters["b"],
                    parameters["r"], parameters["k"], parameters["lambda"],
                    json.dumps(list(treatment_segment_ids)), order_mode,
                    resolution, review_budget,
                ),
            )
            connection.execute(
                """INSERT INTO design_segment_plans (design_id, plan_id)
                   VALUES (?, ?)""",
                (design_id, plan_id),
            )
            block_ids = []
            for block_index, block in enumerate(blocks):
                block_id = "{}:{}".format(design_id, block_index)
                block_ids.append(block_id)
                connection.execute(
                    """INSERT INTO blocks
                       (block_id, design_id, block_index, treatment_ids_json)
                       VALUES (?, ?, ?, ?)""",
                    (
                        block_id, design_id, block_index,
                        json.dumps(list(block)),
                    ),
                )
            for candidate in candidates:
                block_index = int(candidate.block_id)
                connection.execute(
                    """INSERT INTO candidates
                       (candidate_id, design_id, block_id,
                        ordered_clip_ids_json, order_mode, group_element,
                        orbit_id, is_orbit_representative)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        candidate.candidate_id, design_id,
                        block_ids[block_index],
                        json.dumps(list(candidate.clip_ids)),
                        candidate.order_mode, candidate.group_element,
                        candidate.orbit_id,
                        int(candidate.is_orbit_representative),
                    ),
                )
        return design_id

    def get_design_segment_plan(self, design_id):
        with self.connection() as connection:
            row = connection.execute(
                """SELECT plan_id FROM design_segment_plans
                   WHERE design_id = ?""",
                (design_id,),
            ).fetchone()
        if row is None:
            raise KeyError(
                "design has no virtual segment plan: {}".format(design_id)
            )
        return row["plan_id"]

    def get_design(self, design_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM designs WHERE design_id = ?", (design_id,)
            ).fetchone()
        if row is None:
            raise KeyError("unknown design id: {}".format(design_id))
        result = dict(row)
        result["treatment_clip_ids"] = json.loads(
            result.pop("treatment_clip_ids_json")
        )
        return result

    def list_candidates(self, design_id, status=None):
        query = "SELECT * FROM candidates WHERE design_id = ?"
        parameters = [design_id]
        if status is not None:
            query += " AND status = ?"
            parameters.append(status)
        query += " ORDER BY candidate_id"
        with self.connection() as connection:
            rows = connection.execute(query, parameters)
            return [
                dict(row, ordered_clip_ids=json.loads(
                    row["ordered_clip_ids_json"]
                ))
                for row in rows
            ]

    def list_candidate_review_rows(self, design_id):
        with self.connection() as connection:
            rows = connection.execute(
                """SELECT candidates.*,
                          candidate_judgments.outcome AS judgment
                   FROM candidates
                   LEFT JOIN candidate_judgments USING(candidate_id)
                   WHERE design_id = ?
                   ORDER BY candidate_id""",
                (design_id,),
            )
            review_rows = []
            for row in rows:
                candidate = dict(row)
                candidate["ordered_clip_ids"] = json.loads(
                    candidate["ordered_clip_ids_json"]
                )
                candidate["outcome"] = candidate.pop("judgment")
                review_rows.append(candidate)
            return review_rows

    def record_candidate_good(self, candidate_id):
        with self.connection() as connection:
            candidate = connection.execute(
                "SELECT candidate_id FROM candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            if candidate is None:
                raise KeyError(
                    "unknown candidate id: {}".format(candidate_id)
                )
            connection.execute(
                """INSERT INTO candidate_judgments
                   (candidate_id, outcome)
                   VALUES (?, 'good')
                   ON CONFLICT(candidate_id) DO UPDATE SET
                       outcome = 'good',
                       reviewed_at = CURRENT_TIMESTAMP""",
                (candidate_id,),
            )

    def clear_candidate_good(self, candidate_id):
        with self.connection() as connection:
            if connection.execute(
                "SELECT 1 FROM candidates WHERE candidate_id = ?", (candidate_id,)
            ).fetchone() is None:
                raise KeyError("unknown candidate id: {}".format(candidate_id))
            connection.execute(
                "DELETE FROM candidate_judgments WHERE candidate_id = ?",
                (candidate_id,),
            )

    def update_candidate_status(self, candidate_id, status):
        if status not in ("pending", "rendered", "judged"):
            raise ValueError("invalid candidate status: {}".format(status))
        with self.connection() as connection:
            cursor = connection.execute(
                "UPDATE candidates SET status = ? WHERE candidate_id = ?",
                (status, candidate_id),
            )
            if cursor.rowcount != 1:
                raise KeyError("unknown candidate id: {}".format(candidate_id))

    def clip_paths(self, clip_ids: Sequence[str]) -> Dict[str, str]:
        if not clip_ids:
            return {}
        placeholders = ",".join("?" for _ in clip_ids)
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT clip_id, path FROM clips WHERE clip_id IN ({})".format(
                    placeholders
                ),
                tuple(clip_ids),
            )
            found = {row["clip_id"]: row["path"] for row in rows}
        missing = set(clip_ids) - set(found)
        if missing:
            raise KeyError("unknown clip ids: {}".format(", ".join(sorted(missing))))
        return found

    def create_comparison_session(self, design_id, review_budget, seed,
                                  comparisons, session_id=None):
        session_id = session_id or uuid.uuid4().hex
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO comparison_sessions
                   (session_id, design_id, review_budget, seed)
                   VALUES (?, ?, ?, ?)""",
                (session_id, design_id, review_budget, seed),
            )
            for candidate_a, candidate_b in comparisons:
                comparison_id = uuid.uuid4().hex
                connection.execute(
                    """INSERT INTO comparisons
                       (comparison_id, session_id, candidate_a, candidate_b)
                       VALUES (?, ?, ?, ?)""",
                    (comparison_id, session_id, candidate_a, candidate_b),
                )
        return session_id

    def get_comparison_session(self, session_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM comparison_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            raise KeyError("unknown comparison session: {}".format(session_id))
        return dict(row)

    def list_comparisons(self, session_id, pending_only=False):
        query = """SELECT * FROM comparisons
                   WHERE session_id = ?"""
        if pending_only:
            query += " AND outcome IS NULL"
        query += " ORDER BY created_at, comparison_id"
        with self.connection() as connection:
            return [dict(row) for row in connection.execute(query, (session_id,))]

    def record_comparison(self, comparison_id, outcome):
        if outcome not in ("a", "b", "tie"):
            raise ValueError("outcome must be 'a', 'b', or 'tie'")
        with self.connection() as connection:
            cursor = connection.execute(
                """UPDATE comparisons
                   SET outcome = ?, reviewed_at = CURRENT_TIMESTAMP
                   WHERE comparison_id = ? AND outcome IS NULL""",
                (outcome, comparison_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "comparison is unknown or has already been completed"
                )

    def get_completed_comparisons(self, design_id):
        with self.connection() as connection:
            rows = connection.execute(
                """SELECT candidate_a, candidate_b, outcome
                   FROM comparisons JOIN comparison_sessions USING(session_id)
                   WHERE design_id = ? AND outcome IS NOT NULL
                   ORDER BY reviewed_at, comparison_id""",
                (design_id,),
            )
            return [dict(row) for row in rows]

    def save_ratings(self, design_id, method, ratings):
        with self.connection() as connection:
            for candidate_id, result in ratings.items():
                connection.execute(
                    """INSERT INTO ratings
                       (design_id, candidate_id, method, rating, lower_bound,
                        upper_bound, comparison_count)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(design_id, candidate_id, method)
                       DO UPDATE SET rating=excluded.rating,
                         lower_bound=excluded.lower_bound,
                         upper_bound=excluded.upper_bound,
                         comparison_count=excluded.comparison_count,
                         created_at=CURRENT_TIMESTAMP""",
                    (
                        design_id, candidate_id, method, result["rating"],
                        result.get("lower_bound"), result.get("upper_bound"),
                        result["comparison_count"],
                    ),
                )

    def get_ratings(self, design_id, method):
        with self.connection() as connection:
            return [
                dict(row) for row in connection.execute(
                    """SELECT * FROM ratings
                       WHERE design_id = ? AND method = ?
                       ORDER BY rating DESC, candidate_id""",
                    (design_id, method),
                )
            ]
