"""Article text extraction.

Two entry points, because feeds differ:

* ``extract_from_page`` - we downloaded the article page. Trafilatura does the
  heavy lifting (it knows Indian CMS markup well); a BeautifulSoup heuristic is
  the fallback so an extraction failure never loses the story.
* ``extract_from_feed_html`` - the feed already carried the body (Substack,
  some newsletters, Google News descriptions). Trafilatura is skipped: the
  fragment is not a full document, so we clean the DOM ourselves.

Both paths end in ``clean_paragraphs`` which removes the furniture a newspaper
column must not print: author bios, "follow us", "also read", paywall nags,
app promos, tag lists, photo credits and so on.
"""

from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import re
from typing import Iterable

from paperd.contracts import ExtractedBody
from paperd.normalize.htmldom import BLOCK_SELECTOR, CONTAINER_SELECTORS, Document, parse_html

try:  # optional at import time, required in production
    import trafilatura
except ImportError:  # pragma: no cover
    trafilatura = None  # type: ignore[assignment]

try:  # third rung of the ladder
    from readability import Document as ReadabilityDocument
except ImportError:  # pragma: no cover
    ReadabilityDocument = None  # type: ignore[assignment]

from paperd.normalize.boilerplate import (  # noqa: F401 - re-exported for callers
    BLANKLINES,
    BOILERPLATE_PATTERNS,
    JUNK_SELECTORS,
    SHORT_JUNK,
    WHITESPACE,
    _is_boilerplate,
    _squash,
    clean_paragraphs,
)


def _count(text: str) -> tuple[int, int]:
    return len(text.split()), len(text)


def _document(html: str, backend: str | None = None) -> Document:
    """Parse with the configured backend (bs4 by default, selectolax on request)."""
    return parse_html(html, backend)


def _cleaned_document(html: str, backend: str | None = None) -> Document:
    """Parse, then drop the furniture a newspaper column must never print."""
    doc = _document(html, backend)
    doc.remove(JUNK_SELECTORS)
    return doc


# --- metadata ---------------------------------------------------------------

# --- JSON-LD: the first rung of the extraction ladder ------------------------

JSONLD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.IGNORECASE | re.DOTALL
)
#: a JSON-LD articleBody shorter than this is a stub, not the article
JSONLD_MIN_CHARS = 150
READABILITY_TRIGGER_CHARS = 300

ARTICLE_TYPES = {
    "article",
    "newsarticle",
    "analysisnewsarticle",
    "opinionnewsarticle",
    "reportagenewsarticle",
    "blogposting",
}


def _int(value: object) -> int | None:
    try:
        return int(value) if value is not None else None  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _text(value: object, limit: int | None = 1000) -> str | None:
    """Clean a JSON-LD value. ``limit`` caps it, which is right for a name or a
    caption and wrong for a body.

    This helper was used for the article body too, and its 1,000-character cap cut
    every JSON-LD article at about 180 words - a corpus where no story could be
    longer than a brief, and the reason the 200-299 word band was empty.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("name") or value.get("text") or ""
    raw = str(value)
    text = plain_text(raw) if "<" in raw else _squash(raw)
    if limit is not None:
        text = text[:limit]
    return text or None


def _iter_jsonld(node: object):
    if isinstance(node, list):
        for child in node:
            yield from _iter_jsonld(child)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement"):
            if key in node:
                yield from _iter_jsonld(node[key])


def extract_jsonld(html: str) -> tuple[str | None, dict[str, object]]:
    """``articleBody`` and ``ImageObject`` metadata from structured data.

    This is the most reliable rung: the publisher states the body and the image
    credit in machine-readable form, so there is nothing to guess and no
    boilerplate to strip. Covers a large share of the Indian market.
    """
    for block in JSONLD_RE.findall(html or ""):
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        for node in _iter_jsonld(data):
            types = node.get("@type")
            type_set = {str(t).lower() for t in (types if isinstance(types, list) else [types])}
            if not (type_set & ARTICLE_TYPES):
                continue
            body = node.get("articleBody") or node.get("text")
            image = node.get("image")
            image_meta: dict[str, object] = {}
            for candidate in image if isinstance(image, list) else [image]:
                if isinstance(candidate, str):
                    image_meta = {"image_url": candidate}
                elif isinstance(candidate, dict):
                    image_meta = {
                        "image_url": candidate.get("url") or candidate.get("contentUrl"),
                        "image_width": _int(candidate.get("width")),
                        "image_height": _int(candidate.get("height")),
                        "image_credit": _text(
                            candidate.get("creditText") or candidate.get("copyrightHolder")
                        ),
                        "image_caption": _text(
                            candidate.get("caption") or candidate.get("description")
                        ),
                    }
                if image_meta.get("image_url"):
                    break
            if body or image_meta:
                # a body has no character cap: the fitter decides how much of it
                # fits a column, and the copy desk never trims
                return _text(body, limit=None), image_meta
    return None, {}


META_DATE_KEYS = (
    "article:published_time",
    "article:published",
    "og:published_time",
    "datePublished",
    "pubdate",
    "publish-date",
    "publish_date",
    "dc.date",
    "dc.date.issued",
    "date",
    "sailthru.date",
    "parsely-pub-date",
)
META_AUTHOR_KEYS = ("author", "article:author", "sailthru.author", "byl", "dc.creator", "parsely-author")


def _meta(meta: dict[str, str], keys: Iterable[str]) -> str | None:
    for key in keys:
        value = meta.get(key.lower())
        if value:
            return value
    return None


def parse_datetime(value: str | dt.datetime | None) -> dt.datetime | None:
    """Parse the date formats Indian and international feeds actually emit."""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    # ISO 8601 first (handles 'Z' and offsets).
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        pass
    for fmt in (
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S %Z",
        "%a, %d %b %Y %H:%M %z",
        "%d %b %Y %H:%M:%S %z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y%m%dT%H%M%S",
    ):
        try:
            parsed = dt.datetime.strptime(text, fmt)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
    return None


def extract_metadata(html: str, backend: str | None = None) -> dict[str, object]:
    """Title, author, published time and lead image from meta tags."""
    doc = _document(html, backend)
    meta = doc.meta_map()
    data: dict[str, object] = {}

    title = meta.get("og:title") or doc.title()
    if title:
        data["title"] = title

    author = _meta(meta, META_AUTHOR_KEYS)
    if not author:
        author = doc.select_first_text(
            "[rel='author'], .author-name, .byline .name, [itemprop='author']"
        )
    if author:
        data["author"] = _squash(str(author))[:300]

    published = _meta(meta, META_DATE_KEYS)
    if not published:
        published = doc.select_first_attr("time", "datetime") or doc.select_first_text("time")
    if published:
        data["published_at"] = parse_datetime(str(published))

    image = _meta(meta, ("og:image", "twitter:image", "twitter:image:src"))
    if image:
        data["image_url"] = image
    width = _int(meta.get("og:image:width"))
    height = _int(meta.get("og:image:height"))
    if width:
        data["image_width"] = width
    if height:
        data["image_height"] = height
    return data


# --- public extraction API --------------------------------------------------


def extract_from_page(html: str, url: str = "", backend: str | None = None) -> ExtractedBody:
    """Full article page -> clean column text, in order of reliability.

    JSON-LD first (exact, no heuristics), then trafilatura, then readability
    when that came back thin, then our own DOM walk. The path used is recorded
    so a publisher redesign shows up as a method change before it shows up as
    garbage in the paper.
    """
    meta = extract_metadata(html, backend)
    ld_body, ld_image = extract_jsonld(html)
    text = ""
    method = "none"

    if ld_body and len(ld_body) >= JSONLD_MIN_CHARS:
        text, method = ld_body, "jsonld"

    if not text.strip() and trafilatura is not None:
        try:
            extracted = trafilatura.extract(
                html,
                url=url or None,
                include_comments=False,
                include_tables=True,
                include_images=False,
                include_formatting=False,
                include_links=False,
                favor_precision=True,
                deduplicate=True,
                target_language=None,
            )
            if extracted:
                text = extracted
                method = "trafilatura"
        except Exception:  # pragma: no cover - extractor crash must not lose the story
            text = ""

    if len(text.strip()) < READABILITY_TRIGGER_CHARS and ReadabilityDocument is not None:
        try:
            fragment = ReadabilityDocument(html).summary(html_partial=True)
            doc = _cleaned_document(fragment, backend)
            candidate = "\n\n".join(doc.blocks((), BLOCK_SELECTOR))
            if len(candidate) > len(text.strip()):
                text, method = candidate, "readability"
        except Exception:  # noqa: BLE001 - a fallback must never break the story
            pass

    if not text.strip():
        doc = _cleaned_document(html, backend)
        paragraphs = doc.blocks(CONTAINER_SELECTORS, BLOCK_SELECTOR)
        text = "\n\n".join(paragraphs)
        method = "heuristic"

    cleaned, removed = clean_paragraphs(re.split(r"\n+", text))
    words, chars = _count(cleaned)
    image_url = ld_image.get("image_url") or meta.get("image_url")
    return ExtractedBody(
        text=cleaned,
        word_count=words,
        char_count=chars,
        image_url=image_url,  # type: ignore[arg-type]
        image_width=ld_image.get("image_width") or meta.get("image_width"),  # type: ignore[arg-type]
        image_height=ld_image.get("image_height") or meta.get("image_height"),  # type: ignore[arg-type]
        image_credit=ld_image.get("image_credit"),  # type: ignore[arg-type]
        image_caption=ld_image.get("image_caption"),  # type: ignore[arg-type]
        author=meta.get("author"),  # type: ignore[arg-type]
        published_at=meta.get("published_at"),  # type: ignore[arg-type]
        title=meta.get("title"),  # type: ignore[arg-type]
        boilerplate_removed=removed,
        method=method,
    )


def extract_from_feed_html(fragment: str, url: str = "", backend: str | None = None) -> ExtractedBody:
    """Feed-provided body (Substack, newsletter, Google News description)."""
    if not fragment:
        return ExtractedBody(text="", method="feed-empty")
    doc = _cleaned_document(fragment, backend)

    blocks = doc.blocks((), BLOCK_SELECTOR)
    if not blocks:
        whole = doc.text()
        blocks = [whole] if whole else []

    cleaned, removed = clean_paragraphs(blocks)
    words, chars = _count(cleaned)
    return ExtractedBody(
        text=cleaned,
        word_count=words,
        char_count=chars,
        boilerplate_removed=removed,
        method="feed-dom",
    )


def plain_text(fragment: str, backend: str | None = None) -> str:
    """HTML -> single-line text, for summaries and titles."""
    if not fragment:
        return ""
    doc = _document(fragment, backend)
    doc.remove(("script", "style"))
    return doc.text()
