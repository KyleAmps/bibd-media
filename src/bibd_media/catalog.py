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
CREATE INDEX IF NOT EXISTS idx_candidates_design ON candidates(design_id);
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
            connection.executescript(_SCHEMA)
            connection.execute("PRAGMA user_version = 2")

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
