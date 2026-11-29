"""SQLite persistence for jobs and assets.

One connection guarded by a lock: the worker thread and the HTTP event loop
both touch the store, and SQLite writes here are sub-millisecond, so a single
connection is simpler and safer than a pool. WAL mode keeps reads from blocking
behind the worker's progress updates.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from siliconreel.models import Asset, GenerationRequest, Job, JobStatus

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    model         TEXT NOT NULL,
    status        TEXT NOT NULL,
    request_json  TEXT NOT NULL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    started_at    REAL,
    finished_at   REAL,
    progress      REAL NOT NULL DEFAULT 0,
    stage_key     TEXT NOT NULL DEFAULT '',
    output_path   TEXT,
    error_key     TEXT,
    error_detail  TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);

CREATE TABLE IF NOT EXISTS assets (
    id          TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    path        TEXT NOT NULL,
    width       INTEGER NOT NULL,
    height      INTEGER NOT NULL,
    frames      INTEGER NOT NULL,
    duration_s  REAL NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_job ON assets(job_id);
"""

_ACTIVE_STATUSES = (
    JobStatus.PREFLIGHT.value,
    JobStatus.RUNNING.value,
    JobStatus.POSTPROCESS.value,
)


class Store:
    """Durable job queue and asset index."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._migrate()

    def _migrate(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema v{version} is newer than this build (v{SCHEMA_VERSION})"
            )
        if version < SCHEMA_VERSION:
            with self._conn:
                self._conn.executescript(_SCHEMA)
                # PRAGMA does not accept bound parameters; SCHEMA_VERSION is an int constant.
                self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    # ------------------------------------------------------------------ jobs

    def create_job(
        self,
        request: GenerationRequest,
        *,
        job_id: str | None = None,
        now: float | None = None,
    ) -> Job:
        timestamp = time.time() if now is None else now
        identifier = job_id or uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO jobs (id, model, status, request_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    identifier,
                    request.model,
                    JobStatus.QUEUED.value,
                    json.dumps(request.to_dict(), ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
        job = self.get_job(identifier)
        assert job is not None  # just inserted under the same lock
        return job

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return None if row is None else _row_to_job(row)

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Job]:
        query = "SELECT * FROM jobs"
        params: list[object] = []
        if status is not None:
            query += " WHERE status = ?"
            params.append(status.value)
        query += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_row_to_job(row) for row in rows]

    def queued_jobs(self) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status = ? ORDER BY created_at, id",
                (JobStatus.QUEUED.value,),
            ).fetchall()
        return [_row_to_job(row) for row in rows]

    def claim_next(self, *, now: float | None = None) -> Job | None:
        """Atomically move the oldest queued job to ``preflight``.

        Claiming before preflight means a crash during preflight is still
        visible as an interrupted job on restart, rather than looping forever.
        """
        timestamp = time.time() if now is None else now
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT id FROM jobs WHERE status = ? ORDER BY created_at, id LIMIT 1",
                (JobStatus.QUEUED.value,),
            ).fetchone()
            if row is None:
                return None
            job_id = str(row["id"])
            self._conn.execute(
                """
                UPDATE jobs
                   SET status = ?, started_at = ?, updated_at = ?, attempts = attempts + 1
                 WHERE id = ?
                """,
                (JobStatus.PREFLIGHT.value, timestamp, timestamp, job_id),
            )
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        assert row is not None
        return _row_to_job(row)

    def set_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        now: float | None = None,
    ) -> None:
        timestamp = time.time() if now is None else now
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
                (status.value, timestamp, job_id),
            )

    def set_progress(
        self,
        job_id: str,
        progress: float,
        stage_key: str,
        *,
        now: float | None = None,
    ) -> None:
        timestamp = time.time() if now is None else now
        clamped = min(1.0, max(0.0, progress))
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET progress = ?, stage_key = ?, updated_at = ? WHERE id = ?",
                (clamped, stage_key, timestamp, job_id),
            )

    def finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        output_path: str | None = None,
        error_key: str | None = None,
        error_detail: str | None = None,
        now: float | None = None,
    ) -> None:
        if not status.terminal:
            raise ValueError(f"{status.value} is not a terminal status")
        timestamp = time.time() if now is None else now
        progress = 1.0 if status is JobStatus.DONE else 0.0
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE jobs
                   SET status = ?, finished_at = ?, updated_at = ?,
                       progress = ?, output_path = ?, error_key = ?, error_detail = ?
                 WHERE id = ?
                """,
                (
                    status.value,
                    timestamp,
                    timestamp,
                    progress,
                    output_path,
                    error_key,
                    error_detail,
                    job_id,
                ),
            )

    def requeue(self, job_id: str, *, now: float | None = None) -> None:
        """Put a finished job back in the queue, clearing the previous result."""
        timestamp = time.time() if now is None else now
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE jobs
                   SET status = ?, updated_at = ?, started_at = NULL, finished_at = NULL,
                       progress = 0, stage_key = '', output_path = NULL,
                       error_key = NULL, error_detail = NULL
                 WHERE id = ?
                """,
                (JobStatus.QUEUED.value, timestamp, job_id),
            )

    def recover_active_jobs(self, *, now: float | None = None) -> int:
        """Mark jobs left mid-flight by a crash as ``interrupted``.

        Called once on startup, before the worker begins. Returns how many rows
        were changed so the CLI can report it.
        """
        timestamp = time.time() if now is None else now
        placeholders = ",".join("?" for _ in _ACTIVE_STATUSES)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                f"""
                UPDATE jobs
                   SET status = ?, finished_at = ?, updated_at = ?,
                       error_key = ?, progress = 0
                 WHERE status IN ({placeholders})
                """,
                (
                    JobStatus.INTERRUPTED.value,
                    timestamp,
                    timestamp,
                    "error.interrupted",
                    *_ACTIVE_STATUSES,
                ),
            )
            return int(cursor.rowcount)

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
            ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}

    def active_job(self) -> Job | None:
        placeholders = ",".join("?" for _ in _ACTIVE_STATUSES)
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM jobs WHERE status IN ({placeholders}) "
                "ORDER BY started_at DESC LIMIT 1",
                _ACTIVE_STATUSES,
            ).fetchone()
        return None if row is None else _row_to_job(row)

    # ---------------------------------------------------------------- assets

    def add_asset(self, asset: Asset) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO assets (id, job_id, kind, path, width, height, frames,
                                    duration_s, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset.id,
                    asset.job_id,
                    asset.kind,
                    asset.path,
                    asset.width,
                    asset.height,
                    asset.frames,
                    asset.duration_s,
                    asset.size_bytes,
                    asset.created_at,
                ),
            )

    def list_assets(self, job_id: str) -> list[Asset]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM assets WHERE job_id = ? ORDER BY created_at", (job_id,)
            ).fetchall()
        return [_row_to_asset(row) for row in rows]

    def get_asset(self, asset_id: str) -> Asset | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return None if row is None else _row_to_asset(row)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _row_to_job(row: sqlite3.Row) -> Job:
    data: dict[str, Any] = dict(row)
    return Job(
        id=str(data["id"]),
        request=GenerationRequest.from_dict(json.loads(str(data["request_json"]))),
        status=JobStatus(str(data["status"])),
        created_at=float(data["created_at"]),
        updated_at=float(data["updated_at"]),
        started_at=_optional_float(data["started_at"]),
        finished_at=_optional_float(data["finished_at"]),
        progress=float(data["progress"]),
        stage_key=str(data["stage_key"]),
        output_path=_optional_str(data["output_path"]),
        error_key=_optional_str(data["error_key"]),
        error_detail=_optional_str(data["error_detail"]),
        attempts=int(data["attempts"]),
    )


def _row_to_asset(row: sqlite3.Row) -> Asset:
    data: dict[str, Any] = dict(row)
    return Asset(
        id=str(data["id"]),
        job_id=str(data["job_id"]),
        kind=str(data["kind"]),
        path=str(data["path"]),
        width=int(data["width"]),
        height=int(data["height"]),
        frames=int(data["frames"]),
        duration_s=float(data["duration_s"]),
        size_bytes=int(data["size_bytes"]),
        created_at=float(data["created_at"]),
    )


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)
