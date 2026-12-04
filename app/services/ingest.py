"""Decide what an incoming document is, relative to what is already stored."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.db.repository import DocumentRepository
from app.ingestion.extract import Page, fetch_page
from app.ingestion.fetcher import FetchError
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

    def __init__(
        self, message: str, job_id: int, request_id: str, code: str = "invalid_input"
    ) -> None:
        super().__init__(message)
        self.code = code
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
    try:
        return value.astimezone(UTC).isoformat()
    except OverflowError as error:
        raise ValueError("published_at is out of range") from error


def _ingest(
    repo: DocumentRepository,
    text: str,
    url: str | None,
    title: str | None,
    source_name: str | None,
    published_at: datetime | None,
    metadata_sources: dict[str, str],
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
        metadata_sources=metadata_sources,
    )
    return IngestResult(status, document_id, version, original_id)


def _merge_metadata(
    page: Page | None, **given: str | datetime | None
) -> tuple[dict[str, str | datetime | None], dict[str, str]]:
    """User values win over page values. Record where each value came from."""
    values: dict[str, str | datetime | None] = {}
    sources = {"content": "page" if page else "user"}
    for name, value in given.items():
        if isinstance(value, str):
            value = _optional(value)
        origin = "user"
        if value is None and page:
            value, origin = getattr(page, name), "page"
        values[name] = value
        if value is not None:
            sources[name] = origin
    return values, sources


def submit_document(
    repo: DocumentRepository,
    text: str | None = None,
    url: str | None = None,
    title: str | None = None,
    source_name: str | None = None,
    published_at: datetime | None = None,
    fetcher: Callable[[str], Page] = fetch_page,
) -> Submission:
    """Ingest a document and record a job for both success and failure.

    The page is fetched only when no text is given, and outside any transaction.
    """
    request_id = uuid.uuid4().hex
    try:
        url = _optional(url)
        page = None
        if not _optional(text):
            if not url:
                raise ValueError("document text is empty and no url was given")
            canonicalize_url(url)
            page = fetcher(url)
            text = page.text
        values, sources = _merge_metadata(
            page, title=title, source_name=source_name, published_at=published_at
        )
        with repo.transaction():
            result = _ingest(repo, text, url, metadata_sources=sources, **values)
            job_id = repo.insert_job(
                request_id=request_id,
                document_id=result.document_id,
                status="succeeded",
                result=result.status.value,
            )
    except ValueError as error:
        code, message = "invalid_input", str(error)
        if isinstance(error, FetchError):
            code = "fetch_failed"
            message = f"{message}. You can submit the article text instead."
        with repo.transaction():
            job_id = repo.insert_job(
                request_id=request_id, document_id=None, status="failed", error=message
            )
        raise SubmissionError(message, job_id, request_id, code) from error
    return Submission(result, job_id, request_id)
