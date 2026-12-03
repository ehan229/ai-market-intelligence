import pytest

from app.processing.normalize import canonicalize_url, content_hash


def test_tracking_params_case_port_and_fragment_are_ignored():
    messy = "HTTPS://Example.com:443/news/1/?utm_source=x&b=2&a=1&fbclid=z#top"
    assert canonicalize_url(messy) == "https://example.com/news/1?a=1&b=2"


def test_meaningful_query_params_are_kept():
    assert canonicalize_url("https://example.com/a?id=1") != canonicalize_url(
        "https://example.com/a?id=2"
    )


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "example.com/a", "https://"])
def test_invalid_urls_are_rejected(bad):
    with pytest.raises(ValueError):
        canonicalize_url(bad)


def test_hash_ignores_whitespace_and_fullwidth_variants():
    assert content_hash("Acme  raised\n$５Ｍ") == content_hash("Acme raised $5M")


def test_hash_changes_when_a_fact_changes():
    assert content_hash("Acme raised $5M") != content_hash("Acme raised $6M")
