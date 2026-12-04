# AI Market Intelligence

A research tool for tracking news and market events. Early stage: ingestion, safe
web fetching, exact deduplication and a small HTTP API.

## What works today

- Ingest a UTF-8 text file, or fetch a public web page by URL
- SSRF protection: public addresses only, pinned IP, checked redirects, size and time limits
- URL canonicalization and normalized-content hashing
- Four outcomes: `new`, `exact_duplicate`, `same_content`, `updated`
- Version history when the text behind a known URL changes
- SQLite storage with version groups and job records
- FastAPI endpoints to submit and query documents and jobs

## Quick start

Requires Python 3.12+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m app.cli examples/sample_news.txt --url https://example.com/news/1
pytest
```

Run the ingest command twice: the second run reports `exact_duplicate`.

To fetch a page instead: `python -m app.cli --url https://...`

## API

```bash
uvicorn app.api.main:create_app --factory --reload
```

Open http://127.0.0.1:8000/docs. The database path can be set with `APP_DB`.
The API has no authentication; run it locally only.

| Method and path | Purpose |
|---|---|
| POST `/api/v1/documents` | Submit text, or only a URL to fetch it |
| GET `/api/v1/documents` | List the latest version of each document |
| GET `/api/v1/documents/{id}` | Detail and version history |
| GET `/api/v1/jobs/{id}` | Job record |
| GET `/health` | Health check |

A version 0.2 database is upgraded automatically; a 0.1 database must be moved or deleted.

## Design notes

- Exact matching runs first because it is cheap and explainable.
- Reprints are stored with `duplicate_of`, so every source stays traceable.
- Text submitted without a URL preserves a new nonblank source name as a reprint.
  Repeating the same content and source reuses its existing record. Source names
  are trimmed and compared case-sensitively; submissions with no source name or
  URL reuse an existing content match.
- SQLite keeps the early steps simple. PostgreSQL with pgvector is planned
  when semantic search is added; SQL is isolated in `app/db/repository.py`.

## Known limitations

- Rewritten or translated reports are not detected (needs semantic search).
- Line breaks inside Chinese text become spaces, which can change the hash.
- Pages that need JavaScript, a login or a PDF reader cannot be fetched; submit the text.
- Extraction is heuristic: changing page widgets can show up as an `updated` version.
- Environment proxies are ignored. Proxy tools that use fake-IP DNS cause URLs to be
  rejected as non-public addresses.
- DNS lookup time is not covered by the fetch timeout.

## Roadmap (not implemented)

1. LLM fact extraction with evidence quotes
2. PostgreSQL, pgvector and semantic deduplication
3. Docker Compose and CI

## AI assistance

Code and documentation in this repository are drafted with AI assistance (Claude).
I set the requirements and am responsible for reviewing and testing what gets merged.
