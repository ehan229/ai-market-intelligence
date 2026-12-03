"""SQLite storage. All SQL lives here so the database can be swapped later."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY,
    canonical_url TEXT,
    title         TEXT,
    raw_content   TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    version       INTEGER NOT NULL,
    duplicate_of  INTEGER REFERENCES documents(id),
    ingested_at   TEXT NOT NULL,
    UNIQUE (canonical_url, version)
);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);
"""


class DocumentRepository:
    def __init__(self, path: str | Path) -> None:
        # isolation_level=None: transactions are opened explicitly below.
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Hold the write lock so that check-then-insert is atomic."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def latest_by_url(self, canonical_url: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM documents WHERE canonical_url = ? ORDER BY version DESC LIMIT 1",
            (canonical_url,),
        ).fetchone()

    def first_by_hash(self, digest: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM documents WHERE content_hash = ? ORDER BY id LIMIT 1",
            (digest,),
        ).fetchone()

    def insert(
        self,
        *,
        canonical_url: str | None,
        title: str | None,
        raw_content: str,
        digest: str,
        version: int,
        duplicate_of: int | None,
    ) -> int:
        cursor = self._conn.execute(
            "INSERT INTO documents (canonical_url, title, raw_content, content_hash,"
            " version, duplicate_of, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                canonical_url,
                title,
                raw_content,
                digest,
                version,
                duplicate_of,
                datetime.now(UTC).isoformat(),
            ),
        )
        return cursor.lastrowid

    def count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
