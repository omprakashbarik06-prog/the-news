"""Boilerplate removal - the part that decides whether a column looks like a newspaper.

Pure text in, clean paragraphs out. No DOM, no network, no database, so the
rules can be unit-tested against a known paragraph list and tuned by an editor
without touching the extractor.

Two mechanisms, in this order:
  1. DOM-level: ``JUNK_SELECTORS`` deletes containers outright (nav, ads,
     newsletter boxes, author-bio blocks, related-story rails).
  2. Paragraph-level: ``BOILERPLATE_PATTERNS`` catches the furniture that sits
     *inside* the body text - "About the Author", "Also read", paywall nags,
     tag lists, photo credits, copyright lines.

A newspaper column must never end with a subscription pitch, and a bio is the
single thing that ruins most scraped columns.
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Iterable

# --- DOM-level rules ------------------------------------------------------------

JUNK_SELECTORS = [
    "script",
    "style",
    "noscript",
    "iframe",
    "form",
    "nav",
    "aside",
    "footer",
    "header",
    "figure figcaption",
    ".advertisement",
    ".ad",
    ".ads",
    ".promo",
    ".newsletter",
    ".subscribe",
    ".subscription",
    ".paywall",
    ".share",
    ".social",
    ".social-share",
    ".related",
    ".related-articles",
    ".read-more",
    ".comments",
    ".comment",
    ".tags",
    ".tag-list",
    ".author-bio",
    ".author-box",
    ".byline-bio",
    "[class*='author-bio']",
    "[class*='authorBox']",
    "[class*='newsletter']",
    "[class*='subscribe']",
    "[class*='related']",
    "[class*='promo']",
    "[class*='advert']",
    "[id*='newsletter']",
    "[id*='subscribe']",
]

# Paragraph-level boilerplate. Matched case-insensitively against the start of
# the paragraph, or against the whole paragraph for the short ones.
BOILERPLATE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"^(about|meet)\s+the\s+author\b",
        r"^the\s+author\s+(is|was)\b",
        r"^[\w .'-]{2,40}\s+is\s+(a|an|the)\s+(senior\s+|deputy\s+|consulting\s+|associate\s+)?"
        r"(editor|correspondent|reporter|journalist|writer|columnist|analyst|researcher)\b",
        # "<Name> is the deputy director of the <Institution> and teaches at ..."
        r"^[A-Z][\w.'-]+(\s+[A-Z][\w.'-]+){0,3}\s+is\s+(a|an|the)\s+"
        r"(senior\s+|deputy\s+|former\s+|founding\s+|visiting\s+|associate\s+|assistant\s+|managing\s+)?"
        r"(director|editor|correspondent|reporter|journalist|writer|columnist|analyst|researcher|"
        r"professor|fellow|founder|co-founder|consultant|economist|author|contributor|teacher|"
        r"lecturer|scientist|advocate|partner|chair|head|chief|ceo|cto)\b",
        r"^(follow|join)\s+us\s+(on|at)\b",
        r"^follow\s+@",
        r"^subscribe\b",
        r"^sign\s+up\b",
        r"^click\s+here\b",
        r"^(also|read\s+more|more\s+on\s+this|related)\s*[:\-]",
        r"^(also\s+read|read\s+also|see\s+also)\b",
        r"^(advertisement|sponsored|partner\s+content|promoted)\b",
        r"^share\s+this\b",
        r"^download\s+(the\s+)?(app|our\s+app)\b",
        r"^(get|install)\s+the\s+app\b",
        r"^support\s+(our\s+)?journalism\b",
        r"^(this|the)\s+(article|story|piece|report)\s+(was|is)\s+(first\s+)?"
        r"(published|originally\s+published|reproduced)\b",
        r"^\(this\s+(story|article)\b",
        r"^(disclaimer|note)\s*[:\-]",
        r"^(tags?|topics?|filed\s+under|category)\s*[:\-]",
        r"^(photo|image|picture|illustration)\s*(credit|courtesy|source)\b",
        r"^published\s+on\b",
        r"^(updated|last\s+updated)\s*[:\-]",
        r"^listen\s+to\s+this\s+(article|story)\b",
        r"^(premium|subscriber[s]?\s+only|for\s+subscribers)\b",
        r"^watch\s*[:\|]",
        r"^(watch|read)\s+the\s+(full|entire)\b",
        r"^(read|view)\s+more\b",
        r"^copyright\b",
        r"^all\s+rights\s+reserved\b",
        r"^(comments?|leave\s+a\s+comment)\b",
        r"^join\s+the\s+conversation\b",
        r"^(don't|do\s+not)\s+miss\b",
        r"^(in\s+case\s+you\s+missed|icymi)\b",
        r"^we\s+need\s+your\s+support\b",
        r"^(this\s+is\s+a\s+)?(free|exclusive)\s+article\b",
        r"^(gift|unlock)\s+(this\s+)?article\b",
    )
)

# Paragraphs that are pure furniture regardless of wording.
SHORT_JUNK = re.compile(
    r"^[\W_]*(advertisement|ad|share|subscribe|read more|loading\.{0,3}|photo|image|getty|reuters|pti|ani|afp)"
    r"[\W_]*$",
    re.IGNORECASE,
)

WHITESPACE = re.compile(r"[ \t\u00a0\u200b]+")
BLANKLINES = re.compile(r"\n{3,}")


def _squash(text: str) -> str:
    return WHITESPACE.sub(" ", text).strip()


def _is_boilerplate(paragraph: str) -> bool:
    if not paragraph:
        return True
    if SHORT_JUNK.match(paragraph):
        return True
    for pattern in BOILERPLATE_PATTERNS:
        if pattern.match(paragraph):
            return True
    return False


def clean_paragraphs(paragraphs: Iterable[str]) -> tuple[str, int]:
    """Drop furniture paragraphs, normalise typography, keep paragraph breaks."""
    kept: list[str] = []
    removed = 0
    for raw in paragraphs:
        text = _squash(html_lib.unescape(raw or ""))
        if not text:
            continue
        if _is_boilerplate(text):
            removed += 1
            continue
        # Typographic normalisation: newspaper columns want straight quotes and
        # a single dash style, and never a stray non-breaking space.
        text = (
            text.replace("\u2018", "'")
            .replace("\u2019", "'")
            .replace("\u201c", '"')
            .replace("\u201d", '"')
            .replace("\u2013", "-")
            .replace("\u2014", " - ")
            .replace("\u2026", "...")
        )
        text = _squash(text)
        kept.append(text)

    body = "\n\n".join(kept)
    body = BLANKLINES.sub("\n\n", body).strip()
    return body, removed


