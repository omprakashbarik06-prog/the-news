"""Stage 5, part one: drop what cannot be printed.

Spec 7.1. These filters run before any scoring, cost nothing, and remove roughly a
third of the candidate pool. Doing them first matters for a reason beyond speed:
a story that cannot be printed should not influence which page it would have
gone on, and a scored-then-dropped story makes the rejection list lie about why.
"""

from __future__ import annotations

from paperd.language import looks_english
import datetime as dt
import re
from dataclasses import dataclass

#: Spec 7.1: body under this many words cannot carry a column.
MIN_BODY_WORDS = 250

#: Clickbait and engagement-bait patterns. Matched case-insensitively against the
#: headline only - the same words inside body copy are usually a quote.
CLICKBAIT = [
    r"you won'?t believe",
    r"this one (trick|weird|thing)",
    r"what happened next",
    r"\bgone (wrong|viral)\b",
    r"shocking(ly)?",
    r"internet (can'?t stop|is losing)",
    r"\bmust (see|read|watch)\b",
    r"here'?s (why|what|how) .* (will|would|could)",
    r"\b\d+ (things|reasons|ways) (you|to)\b",
    r"nobody (expected|saw)",
]

#: Advertisement, press-release and sponsored markers, in the body or the dek.
COMMERCIAL = [
    r"\bpress release\b",
    r"\bmedia release\b",
    r"\bsponsored (content|post|by)\b",
    r"\badvertisement\b",
    r"\bpaid (post|content|partnership)\b",
    r"\bbrand (post|voice)\b",
    r"\bthis (article|story) (was|is) (produced|paid for) (by|in partnership)\b",
]

CLICKBAIT_RE = [re.compile(p, re.IGNORECASE) for p in CLICKBAIT]
#: A live blog longer than this is a running file. Below it, a "highlights" headline is
#: an ordinary report and prints.
LIVE_BLOG_WORDS = 2500
LIVE_BLOG_RE = re.compile(r"\blive\s*(?:updates?|blog)\b|\bhighlights\b|\bas it happened\b",
                          re.IGNORECASE)
LIVE_BLOG_URL_RE = re.compile(r"/liveblog/|/live-updates?/|/live/", re.IGNORECASE)

COMMERCIAL_RE = [re.compile(p, re.IGNORECASE) for p in COMMERCIAL]


@dataclass(slots=True)
class Candidate:
    """What the filters look at."""

    story_id: int
    headline: str = ""
    summary: str = ""
    #: the first part of the body, for the language test. A feed can carry an English
    #: headline over copy in another language; the body is what settles it.
    body_text: str = ""
    body_words: int = 0
    #: True when the article actually carries body text. A word count alone is not
    #: enough: premium feeds publish a dek and no body, and the count follows the dek.
    has_body: bool = True
    published_at: dt.datetime | None = None
    language: str = "en"
    url: str = ""
    rights: str = "excerpt"
    novelty: str | None = None
    section: str = ""


def why_unprintable(candidate: Candidate, *, suppressed: list[str] | None = None,
                    min_words: int = MIN_BODY_WORDS) -> tuple[str, str] | None:
    """The reason this story cannot run, or None if it can.

    Order matters: the reasons are checked cheapest-first and the first hit wins,
    so the rejection list names the most basic obstacle rather than a later one.
    """
    if candidate.novelty == "repeat":
        return "repeat_of_previous_edition", "already in a previous edition"
    if not candidate.has_body:
        # A feed can carry a word count from its own description while the article
        # page gave us nothing to set. Such a story has a headline and no copy, and
        # the copydesk used to skip it silently - which is how an empty box reached
        # the gate three stages later.
        return "no_body_text", "the article page gave no body"
    if candidate.body_words < min_words:
        # the count belongs in the detail, not in the reason: one code per cause,
        # or the rejection report becomes a histogram instead of a diagnosis
        return "body_too_short", f"{candidate.body_words} words, floor {min_words}"
    if candidate.published_at is None:
        return "no_publication_date", ""
    declared = (candidate.language or "en").lower()
    if declared not in ("en", "en-in", "english"):
        return "language_not_english", f"declared {candidate.language}"

    # The feed's word is not evidence. A source configured as English stamps every item
    # it carries as English, and one edition printed a Finnish article and a Portuguese
    # one across the top of page 10 on that basis. Look at the copy.
    sample = f"{candidate.headline} {candidate.summary} {candidate.body_text[:1200]}"
    if not looks_english(sample):
        return "language_not_english", f"the copy is not English (declared {declared})"

    # A live blog is a running file, not a story. Twelve of them in one corpus came to
    # 36,000 words - the largest 17,687 - because the page carries every timestamped
    # update of the day end to end. One such article needs six pages of a fixed
    # sixteen-page paper, and it blocked twenty other stories from finding a place.
    #
    # Only the long ones are refused: a 300-word "highlights" piece is a report and
    # prints normally. The marker plus the length together say what it is.
    if candidate.body_words > LIVE_BLOG_WORDS and (
            LIVE_BLOG_RE.search(candidate.headline or "")
            or LIVE_BLOG_URL_RE.search(candidate.url or "")):
        return "live_blog", f"{candidate.body_words} words of running updates"

    haystack = f"{candidate.headline} {candidate.summary}"
    for pattern in COMMERCIAL_RE:
        if pattern.search(haystack):
            return "commercial_content", pattern.pattern
    for pattern in CLICKBAIT_RE:
        if pattern.search(candidate.headline or ""):
            return "clickbait_headline", pattern.pattern

    if suppressed:
        for entry in suppressed:
            if entry and entry in (candidate.url or ""):
                return "suppressed", entry

    return None
