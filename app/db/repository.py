"""SQLite storage. All SQL lives here so the database can be swapped later."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id                INTEGER PRIMARY KEY,
    document_group_id INTEGER,
    canonical_url     TEXT,
    title             TEXT,
    source_name       TEXT,
    published_at      TEXT,
    raw_content       TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    version           INTEGER NOT NULL,
    duplicate_of      INTEGER REFERENCES documents(id),
    ingested_at       TEXT NOT NULL,
    metadata_sources  TEXT,
    UNIQUE (canonical_url, version),
    UNIQUE (document_group_id, version)
);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);

CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY,
    request_id  TEXT NOT NULL,
    document_id INTEGER REFERENCES documents(id),
    status      TEXT NOT NULL,
    result      TEXT,
    error       TEXT,
    created_at  TEXT NOT NULL
);
"""

# Columns returned by the list view; the full text is only in the detail view.
SUMMARY_COLUMNS = (
    "id, document_group_id, canonical_url, title, source_name, published_at,"
    " version, duplicate_of, ingested_at"
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class DocumentRepository:
    def __init__(self, path: str | Path) -> None:
        # isolation_level=None: transactions are opened explicitly below.
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        try:
            self._create_schema(path)
        except BaseException:
            self._conn.close()
            raise

    def _create_schema(self, path: str | Path) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        has_tables = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'documents'"
        ).fetchone()
        if has_tables and version == 2:
            self._migrate_from_2()
        elif has_tables and version != SCHEMA_VERSION:
            raise RuntimeError(
                f"database {path} uses an old schema; move or delete it and run again"
            )
        self._conn.executescript(
            f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
        )

    def _migrate_from_2(self) -> None:
        with self.transaction():
            # Another connection may have migrated while this one waited for the lock.
            if self._conn.execute("PRAGMA user_version").fetchone()[0] == 2:
                self._conn.execute("ALTER TABLE documents ADD COLUMN metadata_sources TEXT")
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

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

    def ping(self) -> None:
        self._conn.execute("SELECT 1 FROM documents LIMIT 1")

    # Documents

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

    def first_by_hash_and_source(self, digest: str, source_name: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM documents WHERE content_hash = ? AND source_name = ?"
            " ORDER BY id LIMIT 1",
            (digest, source_name),
        ).fetchone()

    def insert(
        self,
        *,
        document_group_id: int | None,
        canonical_url: str | None,
        title: str | None,
        source_name: str | None,
        published_at: str | None,
        raw_content: str,
        digest: str,
        version: int,
        duplicate_of: int | None,
        metadata_sources: dict[str, str] | None = None,
    ) -> int:
        """Insert a snapshot. A group id of None starts a new version group."""
        document_id = self._conn.execute(
            "INSERT INTO documents (document_group_id, canonical_url, title, source_name,"
            " published_at, raw_content, content_hash, version, duplicate_of, ingested_at,"
            " metadata_sources) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_group_id,
                canonical_url,
                title,
                source_name,
                published_at,
                raw_content,
                digest,
                version,
                duplicate_of,
                _now(),
                json.dumps(metadata_sources) if metadata_sources else None,
            ),
        ).lastrowid
        if document_group_id is None:
            self._conn.execute(
                "UPDATE documents SET document_group_id = id WHERE id = ?", (document_id,)
            )
        return document_id

    def get(self, document_id: int) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()

    def versions(self, document_group_id: int) -> list[sqlite3.Row]:
        return self._conn.execute(
            f"SELECT {SUMMARY_COLUMNS} FROM documents WHERE document_group_id = ? ORDER BY version",
            (document_group_id,),
        ).fetchall()

    def list_latest(self, limit: int, offset: int) -> list[sqlite3.Row]:
        """Newest first, one row (the latest version) per group."""
        return self._conn.execute(
            f"SELECT {SUMMARY_COLUMNS} FROM documents AS d WHERE version ="
            " (SELECT MAX(version) FROM documents"
            "  WHERE document_group_id = d.document_group_id)"
            " ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()

    def count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]

    def count_groups(self) -> int:
        return self._conn.execute(
            "SELECT COUNT(DISTINCT document_group_id) FROM documents"
        ).fetchone()[0]

    # Jobs

    def insert_job(
        self,
        *,
        request_id: str,
        document_id: int | None,
        status: str,
        result: str | None = None,
        error: str | None = None,
    ) -> int:
        return self._conn.execute(
            "INSERT INTO jobs (request_id, document_id, status, result, error, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (request_id, document_id, status, result, error, _now()),
        ).lastrowid

    def get_job(self, job_id: int) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
