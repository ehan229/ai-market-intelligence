import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import create_app  # noqa: E402
from app.ingestion.extract import Page  # noqa: E402
from app.ingestion.fetcher import FetchError  # noqa: E402

BODY = {"text": "Acme raised $5M.", "url": "https://example.com/news/1"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "api.db"))


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_submit_then_query_document_and_job(client):
    first = client.post("/api/v1/documents", json=BODY)
    assert first.status_code == 201
    assert first.json()["status"] == "new"

    again = client.post("/api/v1/documents", json=BODY)
    assert again.status_code == 200
    assert again.json()["status"] == "exact_duplicate"

    document_id = first.json()["document_id"]
    detail = client.get(f"/api/v1/documents/{document_id}").json()
    assert detail["raw_content"] == BODY["text"]
    assert len(detail["versions"]) == 1

    job = client.get(f"/api/v1/jobs/{first.json()['job_id']}").json()
    assert job["status"] == "succeeded"


def test_list_shows_only_latest_version(client):
    client.post("/api/v1/documents", json=BODY)
    client.post("/api/v1/documents", json={**BODY, "text": "Acme raised $6M."})
    listing = client.get("/api/v1/documents").json()
    assert listing["total"] == 1
    assert [item["version"] for item in listing["items"]] == [2]
    assert "raw_content" not in listing["items"][0]


def test_pasted_reprint_preserves_source_and_links_to_original(client):
    body = {"text": "Acme raised $5M.", "source_name": "Outlet A"}
    first = client.post("/api/v1/documents", json=body).json()
    response = client.post("/api/v1/documents", json={**body, "source_name": "Outlet B"})
    assert response.status_code == 201
    reprint = response.json()
    assert reprint["status"] == "same_content"
    assert reprint["duplicate_of"] == first["document_id"]
    detail = client.get(f"/api/v1/documents/{reprint['document_id']}").json()
    assert detail["source_name"] == "Outlet B"
    again = client.post("/api/v1/documents", json={**body, "source_name": "Outlet B"})
    assert again.status_code == 200
    assert again.json()["document_id"] == reprint["document_id"]
    assert client.get("/api/v1/documents").json()["total"] == 2


def test_invalid_input_returns_error_with_job(client):
    response = client.post("/api/v1/documents", json={"text": "   "})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_input"
    assert client.get(f"/api/v1/jobs/{error['job_id']}").json()["status"] == "failed"


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("get", "/api/v1/documents/999", 404, "not_found"),
        ("get", "/api/v1/jobs/999", 404, "not_found"),
        ("get", "/api/v1/documents?limit=0", 422, "invalid_request"),
        ("post", "/api/v1/documents", 422, "invalid_request"),
    ],
)
def test_errors_share_one_format(client, method, path, status, code):
    response = client.request(method, path)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_url_only_submission_and_fetch_failure(tmp_path):
    def fake_fetch(url):
        if url.endswith("/blocked"):
            raise FetchError("the site returned HTTP 403")
        return Page(text="Fetched article text.", title="Fetched title")

    client = TestClient(create_app(tmp_path / "fetch.db", fetcher=fake_fetch))
    created = client.post("/api/v1/documents", json={"url": "https://example.com/ok"})
    assert created.status_code == 201
    detail = client.get(f"/api/v1/documents/{created.json()['document_id']}").json()
    assert detail["title"] == "Fetched title"
    assert detail["metadata_sources"] == {"content": "page", "title": "page"}

    failed = client.post("/api/v1/documents", json={"url": "https://example.com/blocked"})
    assert failed.status_code == 422
    assert failed.json()["error"]["code"] == "fetch_failed"
