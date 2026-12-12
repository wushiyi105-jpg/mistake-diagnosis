"""SQLite persistence for diagnosis versions."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_DB = "build/mistake-diagnosis.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnoses (
    review_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL,
    blocking INTEGER NOT NULL,
    payload TEXT NOT NULL,
    markdown TEXT NOT NULL,
    edits TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_diagnoses_input ON diagnoses(case_id, input_sha256, version);
"""


def db_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get("MISTAKE_DIAGNOSIS_DB", DEFAULT_DB))


class Store:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = db_path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def upsert(self, record: dict[str, Any], markdown: str, edits: list[Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO diagnoses (review_id, case_id, input_sha256, version, status,
                                       total, blocking, payload, markdown, edits, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(review_id) DO UPDATE SET
                    status = excluded.status,
                    total = excluded.total,
                    blocking = excluded.blocking,
                    payload = excluded.payload,
                    markdown = excluded.markdown,
                    edits = excluded.edits,
                    updated_at = excluded.updated_at
                """,
                (
                    record["review_id"],
                    record["case_id"],
                    record["input_sha256"],
                    record["version"],
                    record["status"],
                    record["total"],
                    record["blocking"],
                    json.dumps(record["payload"], ensure_ascii=False),
                    markdown,
                    json.dumps(edits, ensure_ascii=False),
                    record["updated_at"],
                ),
            )

    def next_version(self, case_id: str, input_sha256: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(version) AS version FROM diagnoses "
                "WHERE case_id = ? AND input_sha256 = ?",
                (case_id, input_sha256),
            ).fetchone()
        return int(row["version"] or 0) + 1

    def get(self, review_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM diagnoses WHERE review_id = ?", (review_id,)
            ).fetchone()
        return self._row(row) if row else None

    def get_by_input(self, case_id: str, input_sha256: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM diagnoses WHERE case_id = ? AND input_sha256 = ?
                ORDER BY version DESC LIMIT 1
                """,
                (case_id, input_sha256),
            ).fetchone()
        return self._row(row) if row else None

    def list_reviews(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM diagnoses ORDER BY updated_at DESC, version DESC"
            ).fetchall()
        return [self._row(row) for row in rows]

    def summary(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
                       AVG(total) AS avg_total
                FROM diagnoses
                """
            ).fetchone()
        return {
            "reviews": row["total"] or 0,
            "confirmed": row["confirmed"] or 0,
            "avg_total": round(row["avg_total"], 1) if row["avg_total"] is not None else 0.0,
        }

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "review_id": row["review_id"],
            "case_id": row["case_id"],
            "input_sha256": row["input_sha256"],
            "version": row["version"],
            "status": row["status"],
            "total": row["total"],
            "blocking": row["blocking"],
            "payload": json.loads(row["payload"]),
            "markdown": row["markdown"],
            "edits": json.loads(row["edits"]),
            "updated_at": row["updated_at"],
        }
