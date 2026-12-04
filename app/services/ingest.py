"""Decide what an incoming document is, relative to what is already stored."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.db.repository import DocumentRepository
from app.processing.normalize import canonicalize_url, content_hash, normalize_text


class IngestStatus(StrEnum):
    NEW = "new"
    EXACT_DUPLICATE = "exact_duplicate"  # already stored, nothing written
    SAME_CONTENT = "same_content"  # same text from another source
    UPDATED = "updated"  # known URL, changed text


@dataclass(frozen=True)
class IngestResult:
    status: IngestStatus
    document_id: int
    version: int
    duplicate_of: int | None = None


@dataclass(frozen=True)
class Submission:
    result: IngestResult
    job_id: int
    request_id: str


class SubmissionError(ValueError):
    """Invalid input. The failure is recorded as a job."""

    def __init__(self, message: str, job_id: int, request_id: str) -> None:
        super().__init__(message)
        self.job_id = job_id
        self.request_id = request_id


def _optional(value: str | None) -> str | None:
    """Blank strings are stored as NULL."""
    return value.strip() or None if value else None


def _to_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.utcoffset() is None:
        raise ValueError("published_at must include a timezone")
    return value.astimezone(UTC).isoformat()


def _ingest(
    repo: DocumentRepository,
    text: str,
    url: str | None,
    title: str | None,
    source_name: str | None,
    published_at: datetime | None,
) -> IngestResult:
    """Apply the decision table. The caller must hold a transaction."""
    if not normalize_text(text):
        raise ValueError("document text is empty")

    url = _optional(url)
    source_name = _optional(source_name)
    canonical_url = canonicalize_url(url) if url else None
    published = _to_utc(published_at)
    digest = content_hash(text)

    previous = repo.latest_by_url(canonical_url) if canonical_url else None
    if previous and previous["content_hash"] == digest:
        return IngestResult(
            IngestStatus.EXACT_DUPLICATE,
            previous["id"],
            previous["version"],
            previous["duplicate_of"],
        )

    match = repo.first_by_hash(digest)
    original_id = (match["duplicate_of"] or match["id"]) if match else None

    # A named source adds provenance even without a URL. Reuse its own matching
    # record; unnamed submissions can reuse any record with the same content.
    if match and canonical_url is None:
        source_match = repo.first_by_hash_and_source(digest, source_name) if source_name else match
        if source_match:
            return IngestResult(
                IngestStatus.EXACT_DUPLICATE,
                source_match["id"],
                source_match["version"],
                source_match["duplicate_of"],
            )

    version = previous["version"] + 1 if previous else 1
    if previous:
        status = IngestStatus.UPDATED
    elif match:
        status = IngestStatus.SAME_CONTENT
    else:
        status = IngestStatus.NEW

    document_id = repo.insert(
        document_group_id=previous["document_group_id"] if previous else None,
        canonical_url=canonical_url,
        title=_optional(title),
        source_name=source_name,
        published_at=published,
        raw_content=text,
        digest=digest,
        version=version,
        duplicate_of=original_id,
    )
    return IngestResult(status, document_id, version, original_id)


def submit_document(
    repo: DocumentRepository,
    text: str,
    url: str | None = None,
    title: str | None = None,
    source_name: str | None = None,
    published_at: datetime | None = None,
) -> Submission:
    """Ingest a document and record a job for both success and invalid input."""
    request_id = uuid.uuid4().hex
    try:
        with repo.transaction():
            result = _ingest(repo, text, url, title, source_name, published_at)
            job_id = repo.insert_job(
                request_id=request_id,
                document_id=result.document_id,
                status="succeeded",
                result=result.status.value,
            )
    except ValueError as error:
        with repo.transaction():
            job_id = repo.insert_job(
                request_id=request_id, document_id=None, status="failed", error=str(error)
            )
        raise SubmissionError(str(error), job_id, request_id) from error
    return Submission(result, job_id, request_id)
