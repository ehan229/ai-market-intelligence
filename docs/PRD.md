# AI Market Intelligence: Product Requirements Document

- Version: v0.4
- Date: 2026-12-04
- Repository: https://github.com/ehan229/ai-market-intelligence
- Stage: MVP in development
- Chinese version: `PRD.zh-CN.md` (authoritative if the two differ)

## 1. Overview

A market intelligence tool for researchers and editors. Given a news item or announcement, it determines whether the event was already covered and what is new, finds related history, extracts facts with quoted evidence, and writes a briefing. The need comes from real fintech media research work.

Principles:

1. Conclusions are traceable to source text.
2. Unconfirmed fields are null, never guessed.
3. AI assists; people make the final decision.
4. Published metrics come from real measurements.

| User | Scenario |
|---|---|
| Editor | Check whether an event was covered and whether it has progressed |
| Researcher / analyst | Extract facts, find related history, get a briefing |

## 2. Current Status

| Capability | Status |
|---|---|
| CLI input: text file or URL | Implemented |
| URL canonicalization, content hashing, exact deduplication | Implemented |
| Version history for a URL | Implemented |
| SQLite storage | Implemented (interim) |
| Version group ID, source name and publication time (user-supplied or from the page) | Implemented |
| Job records | Implemented (no per-stage records yet) |
| FastAPI: submit and query documents, query jobs, health check | Implemented (local only, no authentication) |
| Safe web fetching and text extraction | Implemented (not yet verified against real sites) |
| AI analysis, semantic deduplication, retrieval, deployment | Not implemented |

## 3. Scope

**P0 (MVP):** text and public HTML input; exact deduplication and versioning; structured fact extraction with quoted evidence; event-level semantic deduplication and history retrieval; briefing and JSON output (Chinese and English); review flags; FastAPI (demonstrated through its built-in API docs page); automated tests, Docker Compose, English README.

**P1:** Streamlit UI, human editing and feedback, research notes, long-document library and chunking, RSS/API ingestion, hybrid search, entity alias table, cross-source verification, importance scoring, notifications, CI/CD, cloud deployment.

**P2:** company and industry monitoring, cross-event linking, automated reports, multiple users and permissions.

**Non-goals:** automated trading or investment advice, market data terminal, auto-publishing, large-scale crawling, microservices or Kubernetes, training foundation models, PDF parsing (MVP), unlicensed internal data.

## 4. Core Concepts

- **Document snapshot:** the text from one source at one time. Immutable once saved; one row in `documents`.
- **Version group:** `document_group_id` links versions from one source. The same canonical URL belongs to one group; each text without a URL is its own group.
- **Event:** something that happened. Documents and events are many-to-many.
- **Analysis and evidence:** always tied to a specific `document_id`, so old evidence still matches old text after a source changes.
- `duplicate_of` points to the earliest snapshot with identical text and never forms a chain. It may point to an older version in the same group.
- Lists, search and similar results include only the latest version of each group by default. The detail endpoint exposes all versions.

## 5. Functional Requirements and Acceptance Criteria (P0)

### FR-01 Input and metadata

Accepts text or a URL, with optional title, source and publication time.

- Empty content is rejected with a clear error.
- A failed fetch returns the reason and allows the text to be submitted instead.
- Precedence on conflict: user input > page extraction > model extraction. The origin of each value is kept.
- Unavailable fields are null, not empty strings.
- A page is fetched only when a URL is given without text.
- The submitted URL (not the redirect target) and the extracted text are stored; raw HTML is not.

### FR-02 Normalization and exact deduplication

Rules are matched from top to bottom:

| Condition | Result | What is stored |
|---|---|---|
| Same URL, text equals its latest version | `exact_duplicate` | Return the existing record |
| Same URL, text differs from its latest version | `updated` | New version; set `duplicate_of` if any snapshot has the same text |
| No URL, text already stored, source name not yet recorded for it | `same_content` | New source record with `duplicate_of` |
| No URL, text already stored, otherwise | `exact_duplicate` | Return that source's record, or the earliest if no source was given |
| New URL, text already stored | `same_content` | New source record with `duplicate_of` |
| Otherwise | `new` | New record |

- If a URL goes back to an earlier text (for example, a correction is withdrawn), it is `updated` and creates a new version.
- URL canonicalization: lowercase scheme and host; drop default port, fragment, user info, `utm_*`, `fbclid`, `gclid` and trailing path slash; sort query parameters.
- Before hashing: apply Unicode NFKC, collapse all whitespace (including line breaks) to one space, trim; then SHA-256.
- Only body text is compared. A title-only change is not an update.
- Known limitations: NFKC flattens characters such as superscripts (`10²` and `102` hash the same); line breaks in Chinese text become spaces and may change the hash. Reviewed at M3 and kept (changing the rules would invalidate stored hashes).

### FR-03 Fact extraction and evidence

Extract event type, organizations and people, event date, amounts, region, key facts, opinions and uncertainties. See Appendix A.

- Event types are the nine categories in FR-05.
- Each key fact has a stable `fact_id` and a source quote.
- `quote_verified` means only that the quote exists in the given document. **It does not mean the fact is true.** Quote and text are normalized the same way before checking.
- Facts that fail the check are kept and flagged, and are excluded from the factual part of the briefing.
- Relative dates are resolved against the publication time and the original wording is kept. Without a publication time they are not resolved.
- On malformed output, retry at most twice after the first call. If it still fails, keep the document and record the failed stage and reason.

### FR-04 Event-level semantic deduplication

Two questions: **is it the same event, and what does it add?**

1. Take the event elements from FR-03: actor, action, object, time, amount, stage.
2. Retrieve Top-K candidates by embedding the event summary (not the full article), combined with organization names and a time window.
3. An LLM labels each candidate: `same_event`, `related`, `unrelated` or `uncertain`.
4. For `same_event`, compare what is added. Flags are not mutually exclusive:

| Flag | Meaning | Handling |
|---|---|---|
| `has_new_facts` | New facts or progress | Attribute to source |
| `has_commentary` | Author analysis or opinion (e.g. influencer commentary) | Store separately with attribution; not a fact |
| `has_conflict` | Amounts, dates or parties disagree | Keep both claims |

If all three are false, the document is a restatement.

- With no `same_event` candidate, create a new event.
- Document-event links are reversible. Documents are never deleted or merged automatically.
- One article may link to several events.
- Reprints and citations of one origin are not independent corroboration.
- Set `review_required`, with a reason, when the relation is `uncertain`, there is a conflict, a new fact has a single source, or a quote check fails.
- Similar results exclude the current version group.
- Return the vector similarity score separately from the LLM relation and reasoning.
- Same organization but different events must not be labelled the same event.
- Use a Chinese/English embedding model; report cross-language sample size and results separately.

### FR-05 Retrieval, analysis and briefing

Categories: Regulation, Funding, Product Launch, Corporate Development, Market Update, Technology, Security Incident, Financial Results, Research.

- Results include title, source, time and link.
- Results below the similarity threshold are dropped; if none remain, report no related results. The threshold is set from labelled data.
- Time filters use `published_at`. Records without it are excluded when a time filter is active, and the excluded count is returned.
- Entity filters match original and normalized names (NFKC, case-insensitive).
- Analysis separates statements made in the source, opinions in the source, AI inference and unverified information.
- Only actually retrieved records may be cited.
- Facts in a briefing reference `fact_id`.
- Prompts live in versioned template files.

### FR-06 Failures and retries

- Fetch or input validation failure: no document is created; the job record is kept.
- Failure after the document is saved: keep the document; record stage and reason.
- Extraction failure: stop later stages; status `failed`.
- Retrieval or relation failure: still produce a briefing without history; status `partial`.
- Failed re-analysis: the last successful result stays current.
- An exact duplicate with a successful analysis returns it without calling the model; without one, it is processed again.
- Submit and re-analyze endpoints accept an `Idempotency-Key` header. Same key and payload returns the original job without new model calls; same key with a different payload returns 409.
- `request_id` is only for log tracing and is unrelated to the idempotency key.

### FR-07 API

| Method and path | Purpose |
|---|---|
| POST `/api/v1/documents` | Submit and process synchronously |
| GET `/api/v1/documents` | Paginated list |
| GET `/api/v1/documents/{id}` | Detail, versions and analysis |
| GET `/api/v1/documents/{id}/similar` | Similar records |
| POST `/api/v1/documents/{id}/analyze` | Re-analyze, keeping earlier results |
| POST `/api/v1/search` | Semantic search |
| GET `/api/v1/jobs/{id}` | Job record |
| GET `/health` | Health check |

Requests and responses are validated, with a uniform error format. The MVP is synchronous with no task queue.

## 6. Technical Approach and Pipeline

Modular monolith: Python 3.12+, FastAPI, Pydantic, BeautifulSoup, PostgreSQL + pgvector, Pytest, Ruff, Docker Compose.

- Web fetching uses the standard library `http.client` so it can connect to the checked IP.
- SQLite for now; migrate to PostgreSQL before semantic retrieval, adding SQLAlchemy and Alembic.
- LLM and embedding calls go through an adapter, with a mock implementation that needs no API key.
- Deterministic pipeline for the MVP; consider LangGraph only if branching becomes complex.

Pipeline: validate input → get text → normalize and exact deduplication → save document and job → extract facts and check evidence → vector retrieval → relation and increment assessment → write briefing → save analysis and status.

Model calls are not wrapped in a database transaction. Saved content stays queryable after a mid-pipeline failure.

## 7. Data Model (target design)

| Table | Main fields |
|---|---|
| documents | document_group_id, canonical_url, version, title, source_name, raw_content, content_hash, duplicate_of, published_at, ingested_at, language, metadata_sources |
| events | summary, event_type, created_at |
| document_events | document_id, event_id, relation, has_new_facts, has_commentary, has_conflict, similarity, reasoning, review_required |
| embeddings | document_id, event_id, embedding, model |
| analyses | document_id, model, prompt_version, schema_version, result, created_at |
| evidence | analysis_id, document_id, fact_id, quote, quote_verified |
| jobs | request_id, idempotency_key, payload_hash, document_id (nullable), status, created_at |
| job_stages | job_id, stage, status, duration_ms, tokens, cost, error |
| feedback (P1) | target_type, target_id, original, corrected, comment |

All times are stored in UTC.

## 8. Security and Compliance

- Secrets only in environment variables; provide `.env.example`.
- SSRF protection: restrict schemes, reject private addresses, check every redirect, handle DNS rebinding, limit response size and timeouts. Only default ports 80/443; environment proxies are not used.
- Treat web content as untrusted input and guard against prompt injection.
- Authentication and rate limiting are required before cloud deployment.
- Commit only self-written, fictional or clearly licensed samples. Do not publish a former employer's prompts or editorial rules without confirmation.

## 9. Evaluation

| Subject | Metrics |
|---|---|
| Relation assessment | Per-class precision, recall, F1; same-event false positive rate |
| Increment flags | Precision and recall for each flag |
| Retrieval | Recall@K, Precision@K, MRR |
| Extraction | Date and amount accuracy, key fact coverage, quote check pass rate |
| Engineering | Latency, failure rate, tokens and cost per document |

Initial target: at least 60 hand-labelled article pairs covering restatement, commentary, progress, conflict, related and unrelated, including some Chinese-English pairs. Keep threshold-tuning data separate from test data. State sample size and limitations.

## 10. Milestones

| Milestone | Content | Done when |
|---|---|---|
| M1 (done) | Ingestion and exact deduplication | Tests pass; pushed |
| M2 (done) | Version group ID, FastAPI submit and query, job records | FR-02 table is tested |
| M3 | Safe web fetching | SSRF cases are tested |
| M4 | Extraction, evidence checks, failures and idempotency | Schema finalized; one end-to-end case |
| M5 | PostgreSQL, event-level deduplication, retrieval | First evaluation results |
| M6 | Docker Compose, README | Fresh setup runs in mock mode without an API key |

End-to-end verification with real models is run and recorded separately.

## 11. MVP Definition of Done

- All acceptance criteria in FR-01 to FR-07 are met.
- Core logic has automated tests.
- Starts with Docker Compose.
- English README, legal sample data and a reproducible evaluation script; only measured metrics are published.
- No secrets or unauthorized content in the repository.

## 12. Open Items

- LLM and embedding providers; budget limit.
- Whether the earlier news assistant code can be recovered.
- Open-source license.

## Appendix A: Extraction Example (fictional, v1 draft)

At M4 the Pydantic models become authoritative and export the JSON Schema. All fields are required unless nullable; empty lists are `[]`. Nullable: `event_date`, `amounts[].value`, `amounts[].currency`, `region`, `opinions[].author`.

Source text: `Example Pay said on Monday it raised $5 million in a seed round. We think merchant settlement is heating up.`
Assumed publication date: 2026-12-02.

```json
{
  "schema_version": "1",
  "document_id": 1,
  "events": [
    {
      "event_type": "Funding",
      "summary": "Example Pay raised a USD 5 million seed round.",
      "entities": [{"name": "Example Pay", "type": "organization"}],
      "event_date": {"value": "2026-11-30", "original_text": "on Monday"},
      "amounts": [{"value": "5000000", "currency": "USD", "original_text": "$5 million"}],
      "region": null,
      "facts": [
        {
          "fact_id": "f1",
          "statement": "Example Pay raised USD 5 million in a seed round.",
          "quote": "it raised $5 million in a seed round",
          "quote_verified": true
        }
      ],
      "opinions": [{"author": null, "statement": "Merchant settlement is heating up."}],
      "uncertainties": []
    }
  ]
}
```

`quote_verified` is set by code, never taken from the model. `fact_id` is unique within one analysis and is referenced together with the analysis ID. Amounts are decimal strings in whole currency units. Briefing format: `{"sentences": [{"text": "...", "fact_ids": ["f1"]}]}`.
