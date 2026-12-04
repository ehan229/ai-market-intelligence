import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.cli import main
from app.db.repository import DocumentRepository
from app.ingestion.extract import Page
from app.ingestion.fetcher import FetchError
from app.services.ingest import IngestStatus, SubmissionError, submit_document

URL = "https://example.com/news/1"
OTHER_URL = "https://example.org/reprint"


def ingest_document(repo, text, **kwargs):
    return submit_document(repo, text, **kwargs).result


@pytest.fixture
def repo(tmp_path):
    repository = DocumentRepository(tmp_path / "test.db")
    yield repository
    repository.close()


def test_resubmitting_is_idempotent(repo):
    first = ingest_document(repo, "Acme raised $5M.", url=URL)
    second = ingest_document(repo, "Acme raised  $5M.", url=URL + "?utm_source=x")
    assert first.status == IngestStatus.NEW
    assert second.status == IngestStatus.EXACT_DUPLICATE
    assert second.document_id == first.document_id
    assert repo.count() == 1


def test_changed_content_at_same_url_creates_a_version(repo):
    ingest_document(repo, "Acme raised $5M.", url=URL)
    updated = ingest_document(repo, "Correction: Acme raised $6M.", url=URL)
    assert updated.status == IngestStatus.UPDATED
    assert updated.version == 2
    assert repo.count() == 2


def test_reprint_keeps_its_source_and_points_to_the_original(repo):
    first = ingest_document(repo, "Acme raised $5M.", url=URL)
    reprint = ingest_document(repo, "Acme raised $5M.", url=OTHER_URL)
    assert reprint.status == IngestStatus.SAME_CONTENT
    assert reprint.duplicate_of == first.document_id
    assert repo.count() == 2


def test_pasted_text_without_url_is_not_stored_twice(repo):
    ingest_document(repo, "Acme raised $5M.")
    again = ingest_document(repo, "Acme raised $5M.")
    assert again.status == IngestStatus.EXACT_DUPLICATE
    assert repo.count() == 1


@pytest.mark.parametrize("original_url", [None, URL])
def test_pasted_reprint_preserves_source_and_repeated_source_is_idempotent(repo, original_url):
    first = ingest_document(repo, "alpha", url=original_url, source_name="Outlet A")
    reprint = ingest_document(repo, "alpha", source_name="  Outlet B  ")
    again = ingest_document(repo, "alpha", source_name="Outlet B")

    assert reprint.status == IngestStatus.SAME_CONTENT
    assert reprint.document_id != first.document_id
    assert reprint.duplicate_of == first.document_id
    assert repo.get(reprint.document_id)["source_name"] == "Outlet B"
    assert again.status == IngestStatus.EXACT_DUPLICATE
    assert again.document_id == reprint.document_id
    assert repo.count() == 2


def test_named_source_is_preserved_when_original_source_is_unknown(repo):
    first = ingest_document(repo, "alpha")
    named = ingest_document(repo, "alpha", source_name="Outlet A")
    assert named.status == IngestStatus.SAME_CONTENT
    assert named.duplicate_of == first.document_id
    assert repo.get(named.document_id)["source_name"] == "Outlet A"
    assert repo.get(first.document_id)["source_name"] is None
    assert repo.count() == 2


@pytest.mark.parametrize("submitted_source", ["Outlet A", None, "  "])
def test_pasted_text_with_no_new_source_reuses_existing_record(repo, submitted_source):
    first = ingest_document(repo, "alpha", url=URL, source_name="Outlet A")
    again = ingest_document(repo, "alpha", source_name=submitted_source)
    assert again.status == IngestStatus.EXACT_DUPLICATE
    assert again.document_id == first.document_id
    assert repo.count() == 1


def test_empty_text_is_rejected(repo):
    with pytest.raises(ValueError):
        ingest_document(repo, " \n ")
    assert repo.count() == 0


def test_cli_reports_a_missing_file(tmp_path, capsys):
    code = main([str(tmp_path / "missing.txt"), "--db", str(tmp_path / "a.db")])
    assert code == 1
    assert "error:" in capsys.readouterr().err


def test_changed_url_text_matching_another_document_is_an_update(repo):
    ingest_document(repo, "alpha", url=URL)
    other = ingest_document(repo, "beta", url=OTHER_URL)
    result = ingest_document(repo, "beta", url=URL)
    assert result.status == IngestStatus.UPDATED
    assert result.duplicate_of == other.document_id


def test_reverting_to_old_text_creates_a_version_in_the_same_group(repo):
    first = ingest_document(repo, "alpha", url=URL)
    ingest_document(repo, "beta", url=URL)
    reverted = ingest_document(repo, "alpha", url=URL)
    assert (reverted.status, reverted.version) == (IngestStatus.UPDATED, 3)
    assert reverted.duplicate_of == first.document_id
    assert len(repo.versions(first.document_id)) == 3
    assert [row["version"] for row in repo.list_latest(10, 0)] == [3]
    assert repo.count_groups() == 1


def test_texts_without_url_form_separate_groups(repo):
    ingest_document(repo, "alpha")
    ingest_document(repo, "beta")
    assert repo.count_groups() == 2


def test_metadata_is_stored_in_utc_and_blanks_become_null(repo):
    published = datetime(2026, 12, 4, 8, 0, tzinfo=timezone(timedelta(hours=8)))
    result = ingest_document(repo, "alpha", title="  ", published_at=published)
    row = repo.get(result.document_id)
    assert row["title"] is None
    assert row["published_at"] == "2026-12-04T00:00:00+00:00"


def test_successful_submission_records_a_job(repo):
    submission = submit_document(repo, "alpha")
    job = repo.get_job(submission.job_id)
    assert (job["status"], job["result"]) == ("succeeded", "new")
    assert job["document_id"] == submission.result.document_id


@pytest.mark.parametrize(
    "kwargs",
    [{"url": "file:///etc/passwd"}, {"published_at": datetime(2026, 12, 4)}],
)
def test_invalid_input_records_a_failed_job_and_no_document(repo, kwargs):
    with pytest.raises(SubmissionError) as caught:
        submit_document(repo, "alpha", **kwargs)
    job = repo.get_job(caught.value.job_id)
    assert job["status"] == "failed"
    assert job["document_id"] is None
    assert repo.count() == 0


def test_old_database_is_rejected_with_a_clear_message(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY)")
    old.close()
    with pytest.raises(RuntimeError, match="old schema"):
        DocumentRepository(path)


PUBLISHED = datetime(2026, 12, 4, tzinfo=timezone(timedelta(hours=8)))
PAGE = Page(text="alpha", title="Page title", source_name="Page site", published_at=PUBLISHED)


def test_url_only_submission_fetches_and_records_metadata_origin(repo):
    submission = submit_document(repo, url=URL, title="My title", fetcher=lambda url: PAGE)
    row = repo.get(submission.result.document_id)
    assert (row["raw_content"], row["title"], row["source_name"]) == (
        "alpha",
        "My title",
        "Page site",
    )
    assert json.loads(row["metadata_sources"]) == {
        "content": "page",
        "title": "user",
        "source_name": "page",
        "published_at": "page",
    }


def test_given_text_is_never_replaced_by_a_fetch(repo):
    def fail(url):
        raise AssertionError("must not fetch")

    result = submit_document(repo, "alpha", url=URL, fetcher=fail).result
    row = repo.get(result.document_id)
    assert json.loads(row["metadata_sources"]) == {"content": "user"}


def test_failed_fetch_records_a_job_and_no_document(repo):
    def broken(url):
        raise FetchError("the site returned HTTP 403")

    with pytest.raises(SubmissionError) as caught:
        submit_document(repo, url=URL, fetcher=broken)
    assert caught.value.code == "fetch_failed"
    assert "submit the article text" in str(caught.value)
    assert repo.get_job(caught.value.job_id)["status"] == "failed"
    assert repo.count() == 0


def test_out_of_range_date_is_invalid_input(repo):
    with pytest.raises(SubmissionError, match="out of range"):
        submit_document(repo, "alpha", published_at=datetime(1, 1, 1, tzinfo=PUBLISHED.tzinfo))


def test_version_2_database_is_migrated_without_losing_data(tmp_path):
    path = tmp_path / "v2.db"
    repo = DocumentRepository(path)
    submit_document(repo, "alpha")
    repo.close()
    old = sqlite3.connect(path)
    old.executescript("ALTER TABLE documents DROP COLUMN metadata_sources; PRAGMA user_version=2;")
    old.close()

    migrated = DocumentRepository(path)
    assert migrated.get(1)["raw_content"] == "alpha"
    assert submit_document(migrated, "beta").result.document_id == 2
    migrated.close()
