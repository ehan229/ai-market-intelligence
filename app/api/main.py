"""HTTP layer. Business rules stay in app.services; this file only translates."""

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field
from starlette.exceptions import HTTPException

from app.db.repository import DocumentRepository
from app.ingestion.extract import Page, fetch_page
from app.services.ingest import IngestStatus, SubmissionError, submit_document

MAX_ID = 2**63 - 1
RecordId = Annotated[int, PathParam(ge=1, le=MAX_ID)]


class DocumentIn(BaseModel):
    """Send text, or only a url to have the page fetched."""

    text: str | None = Field(default=None, max_length=200_000)
    url: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=500)
    source_name: str | None = Field(default=None, max_length=200)
    published_at: AwareDatetime | None = None


class SubmissionOut(BaseModel):
    status: IngestStatus
    document_id: int
    version: int
    duplicate_of: int | None
    job_id: int
    request_id: str


class DocumentSummary(BaseModel):
    id: int
    document_group_id: int
    canonical_url: str | None
    title: str | None
    source_name: str | None
    published_at: str | None
    version: int
    duplicate_of: int | None
    ingested_at: str


class DocumentDetail(DocumentSummary):
    raw_content: str
    metadata_sources: dict[str, str] | None
    versions: list[DocumentSummary]


class DocumentList(BaseModel):
    items: list[DocumentSummary]
    total: int
    limit: int
    offset: int


class JobOut(BaseModel):
    id: int
    request_id: str
    document_id: int | None
    status: str
    result: str | None
    error: str | None
    created_at: str


def _error(status_code: int, code: str, message: str, **extra: object) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, **extra}},
    )


def create_app(
    db_path: str | Path | None = None, fetcher: Callable[[str], Page] = fetch_page
) -> FastAPI:
    path = Path(db_path or os.getenv("APP_DB", "data/app.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="AI Market Intelligence", version="0.3.0")

    @contextmanager
    def repository() -> Iterator[DocumentRepository]:
        # One connection per request, used only by the thread that opened it.
        repo = DocumentRepository(path)
        try:
            yield repo
        finally:
            repo.close()

    @app.exception_handler(SubmissionError)
    def invalid_submission(request: Request, error: SubmissionError) -> JSONResponse:
        return _error(422, error.code, str(error), job_id=error.job_id, request_id=error.request_id)

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        message = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        return _error(422, "invalid_request", message)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, error: HTTPException) -> JSONResponse:
        code = "not_found" if error.status_code == 404 else "http_error"
        return _error(error.status_code, code, str(error.detail))

    @app.exception_handler(Exception)
    def internal_error(request: Request, error: Exception) -> JSONResponse:
        # Details stay in the server log, not in the response.
        return _error(500, "internal_error", "internal server error")

    @app.get("/health")
    def health() -> dict[str, str]:
        with repository() as repo:
            repo.ping()
        return {"status": "ok"}

    @app.post("/api/v1/documents", status_code=201)
    def create_document(body: DocumentIn, response: Response) -> SubmissionOut:
        with repository() as repo:
            submission = submit_document(repo, **body.model_dump(), fetcher=fetcher)
        result = submission.result
        if result.status == IngestStatus.EXACT_DUPLICATE:
            response.status_code = 200
        return SubmissionOut(
            status=result.status,
            document_id=result.document_id,
            version=result.version,
            duplicate_of=result.duplicate_of,
            job_id=submission.job_id,
            request_id=submission.request_id,
        )

    @app.get("/api/v1/documents")
    def list_documents(
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=MAX_ID)] = 0,
    ) -> DocumentList:
        with repository() as repo:
            items = [dict(row) for row in repo.list_latest(limit, offset)]
            total = repo.count_groups()
        return DocumentList(items=items, total=total, limit=limit, offset=offset)

    @app.get("/api/v1/documents/{document_id}")
    def get_document(document_id: RecordId) -> DocumentDetail:
        with repository() as repo:
            row = repo.get(document_id)
            if row is None:
                raise HTTPException(404, "document not found")
            versions = [dict(item) for item in repo.versions(row["document_group_id"])]
        record = dict(row)
        stored = record.pop("metadata_sources")
        return DocumentDetail(
            **record,
            metadata_sources=json.loads(stored) if stored else None,
            versions=versions,
        )

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: RecordId) -> JobOut:
        with repository() as repo:
            row = repo.get_job(job_id)
        if row is None:
            raise HTTPException(404, "job not found")
        return JobOut(**dict(row))

    return app
