from datetime import UTC, datetime

import pytest

from app.ingestion.extract import extract
from app.ingestion.fetcher import FetchError, Response

BODY = "Example Pay raised five million dollars in a seed round this week."


def page(html: str, charset: str | None = "utf-8", encoding: str = "utf-8"):
    return Response("https://example.com/a", html.encode(encoding), "text/html", charset)


def test_extracts_article_and_metadata_without_navigation():
    result = extract(
        page(f"""<!doctype html><html><head><title>Fallback</title>
        <meta property="og:title" content="Seed round">
        <meta property="og:site_name" content="Example News">
        <meta property="article:published_time" content="2026-12-04T08:00:00+08:00">
        </head><body><nav>Home Markets</nav><!-- hidden note -->
        <article><h1>Seed round</h1><p>{BODY}</p><script>var x = 1;</script></article>
        <footer>Copyright</footer></body></html>""")
    )
    assert (result.title, result.source_name) == ("Seed round", "Example News")
    assert result.published_at.astimezone(UTC) == datetime(2026, 12, 4, tzinfo=UTC)
    assert BODY in result.text
    for noise in ("Home Markets", "hidden note", "var x", "Copyright"):
        assert noise not in result.text


def test_missing_or_naive_metadata_stays_none():
    result = extract(
        page(f"""<html><head><meta property="article:published_time" content="2026-12-04">
        </head><body><p>{BODY}</p></body></html>""")
    )
    assert (result.title, result.source_name, result.published_at) == (None, None, None)


def test_small_article_card_does_not_replace_the_main_text():
    long_text = " ".join([BODY] * 10)
    result = extract(page(f"<body><article>Related</article><div><p>{long_text}</p></div></body>"))
    assert long_text in result.text


def test_inline_tags_do_not_split_chinese_text():
    sentence = "示例支付公司本周宣布完成五百万美元种子轮融资，用于开发面向小商户的结算工具。"
    html = f"<body><p>{sentence[:4]}<b>{sentence[4:8]}</b>{sentence[8:]}</p></body>"
    assert extract(page(html)).text == sentence


@pytest.mark.parametrize("header_charset", ["gb2312", None])
def test_chinese_legacy_encoding(header_charset):
    sentence = "示例支付公司本周宣布完成五百万美元种子轮融资，用于开发面向小商户的结算工具。"
    html = f'<html><head><meta charset="gbk"></head><body><p>{sentence}</p></body></html>'
    assert extract(page(html, charset=header_charset, encoding="gbk")).text == sentence


def test_page_without_text_is_an_error():
    with pytest.raises(FetchError, match="no article text"):
        extract(page("<body><div id='app'></div><script>render()</script></body>"))
