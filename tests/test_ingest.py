import pytest

from app.cli import main
from app.db.repository import DocumentRepository
from app.services.ingest import IngestStatus, ingest_document

URL = "https://example.com/news/1"
OTHER_URL = "https://example.org/reprint"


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


def test_empty_text_is_rejected(repo):
    with pytest.raises(ValueError):
        ingest_document(repo, " \n ")
    assert repo.count() == 0


def test_cli_reports_a_missing_file(tmp_path, capsys):
    code = main([str(tmp_path / "missing.txt"), "--db", str(tmp_path / "a.db")])
    assert code == 1
    assert "error:" in capsys.readouterr().err
