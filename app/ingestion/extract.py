"""Turn a downloaded page into a title, article text and metadata."""

import codecs
import re
from dataclasses import dataclass
from datetime import datetime

from bs4 import BeautifulSoup
from bs4.element import PreformattedString

from app.ingestion.fetcher import FetchError, Response, fetch

MIN_TEXT_CHARS = 30
MAX_TEXT_CHARS = 200_000
NOISE = ["script", "style", "noscript", "template", "svg", "nav", "header", "footer",
         "aside", "iframe", "button", "select"]  # fmt: skip
BLOCKS = ["p", "div", "section", "article", "main", "li", "ul", "ol", "tr", "table",
          "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"]  # fmt: skip


@dataclass(frozen=True)
class Page:
    text: str
    title: str | None = None
    source_name: str | None = None
    published_at: datetime | None = None


def _charset(name: str | None) -> str | None:
    if not name:
        return None
    try:
        canonical = codecs.lookup(name).name
    except LookupError:
        return None
    # GB18030 is a superset and many pages mislabel it.
    return "gb18030" if canonical in {"gb2312", "gbk"} else canonical


def _meta(soup: BeautifulSoup, attribute: str, value: str) -> str | None:
    tag = soup.find("meta", attrs={attribute: value})
    content = " ".join(str(tag.get("content") or "").split()) if tag else ""
    return content or None


def _published_at(soup: BeautifulSoup) -> datetime | None:
    """Only explicit metadata with a timezone is trusted; otherwise None."""
    raw = _meta(soup, "property", "article:published_time") or _meta(
        soup, "itemprop", "datePublished"
    )
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None and 1900 < parsed.year < 9999 else None


def _lines(text: str) -> str:
    return "\n".join(line for line in (" ".join(raw.split()) for raw in text.split("\n")) if line)


def _article_text(soup: BeautifulSoup) -> str:
    for node in soup.find_all(string=lambda value: isinstance(value, PreformattedString)):
        node.extract()  # comments, doctype and the like
    for tag in soup.find_all(NOISE):
        tag.extract()
    # Newlines in the HTML source are only spaces; block tags create real breaks.
    for node in soup.find_all(string=True):
        node.replace_with(re.sub(r"\s+", " ", str(node)))
    for tag in soup.find_all("br"):
        tag.replace_with("\n")
    for tag in soup.find_all(BLOCKS):
        tag.insert(0, "\n")
        tag.append("\n")

    body = soup.body or soup
    whole = _lines(body.get_text())
    candidates = [_lines(tag.get_text()) for tag in body.find_all(["article", "main"])]
    best = max(candidates, key=len, default="")
    # A small <article> is often a teaser card, so require a reasonable share.
    return best if len(best) >= max(200, len(whole) * 0.3) else whole


def extract(response: Response) -> Page:
    if response.content_type == "text/plain":
        text = response.body.decode(_charset(response.charset) or "utf-8", errors="replace")
        page = Page(text=_lines(text))
    else:
        try:
            soup = BeautifulSoup(
                response.body, "html.parser", from_encoding=_charset(response.charset)
            )
            heading = soup.find("h1")
            title = (
                _meta(soup, "property", "og:title")
                or (soup.title and " ".join(soup.title.get_text().split()))
                or (heading and " ".join(heading.get_text().split()))
            )
            source_name = _meta(soup, "property", "og:site_name")
            published_at = _published_at(soup)
            page = Page(
                text=_article_text(soup),
                title=title[:500] if title else None,
                source_name=source_name[:200] if source_name else None,
                published_at=published_at,
            )
        except RecursionError as error:
            raise FetchError("the page structure is too complex to parse") from error

    if len(page.text) < MIN_TEXT_CHARS:
        raise FetchError("no article text was found (the page may need JavaScript)")
    if len(page.text) > MAX_TEXT_CHARS:
        raise FetchError("the page text is too long")
    return page


def fetch_page(url: str) -> Page:
    return extract(fetch(url))
