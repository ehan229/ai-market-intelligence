# AI Market Intelligence

A research tool for tracking news and market events. Early stage: only the ingestion
and exact-deduplication core exists so far.

## What works today

- Ingest a UTF-8 text file, optionally with its source URL (the URL is not fetched)
- URL canonicalization and normalized-content hashing
- Four outcomes: `new`, `exact_duplicate`, `same_content`, `updated`
- Version history when the text behind a known URL changes
- SQLite storage, no third-party runtime dependencies

## Quick start

Requires Python 3.12+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pytest ruff
python -m app.cli examples/sample_news.txt --url https://example.com/news/1
pytest
```

Run the ingest command twice: the second run reports `exact_duplicate`.

## Design notes

- Exact matching runs first because it is cheap and explainable.
- Reprints are stored with `duplicate_of`, so every source stays traceable.
- SQLite keeps this first step dependency-free. PostgreSQL with pgvector is planned
  when semantic search is added; SQL is isolated in `app/db/repository.py`.

## Known limitations

- Rewritten or translated reports are not detected (needs semantic search).
- Line breaks inside Chinese text become spaces, which can change the hash.

## Roadmap (not implemented)

1. FastAPI endpoints
2. Safe URL fetching with SSRF protection
3. LLM fact extraction with evidence quotes
4. PostgreSQL, pgvector and semantic deduplication
5. Docker Compose and CI
