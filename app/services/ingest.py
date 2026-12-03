"""Decide what an incoming document is, relative to what is already stored."""

from dataclasses import dataclass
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


def ingest_document(
    repo: DocumentRepository,
    text: str,
    url: str | None = None,
    title: str | None = None,
) -> IngestResult:
    if not normalize_text(text):
        raise ValueError("document text is empty")

    canonical_url = canonicalize_url(url) if url else None
    digest = content_hash(text)

    with repo.transaction():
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

        # Pasted text with no URL adds no new provenance, so it is not stored twice.
        if match and canonical_url is None:
            return IngestResult(
                IngestStatus.EXACT_DUPLICATE,
                match["id"],
                match["version"],
                match["duplicate_of"],
            )

        version = previous["version"] + 1 if previous else 1
        if previous:
            status = IngestStatus.UPDATED
        elif match:
            status = IngestStatus.SAME_CONTENT
        else:
            status = IngestStatus.NEW

        document_id = repo.insert(
            canonical_url=canonical_url,
            title=title,
            raw_content=text,
            digest=digest,
            version=version,
            duplicate_of=original_id,
        )
        return IngestResult(status, document_id, version, original_id)
