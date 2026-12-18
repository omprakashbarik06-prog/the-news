"""Stage 5, part two: rank a story.

Spec 7.2, implemented as written:

    score = 0.30 A + 0.20 R + 0.15 P + 0.15 L + 0.10 N + 0.10 D - penalties

Every term is normalised to 0..1, the weights come from config/desks.yaml, and the
penalties are subtracted afterwards and kept separate - an exception should be
visible in ``score_parts`` when someone asks why a story ran where it did.

``score_parts`` is the audit trail, not a debugging convenience: "why is this on
page five" is answered by six numbers and a penalty, and nothing else.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field

#: Spec 7.2: prominence saturates at 40 outlets, so log(1+n)/log(41).
PROMINENCE_CEILING = 41

OPINION_HEADLINE = re.compile(
    r"^(why|how|what|let|stop|don'?t|we must|it'?s time|the case (for|against)|in defence of)\b",
    re.IGNORECASE,
)
PRESS_RELEASE_MARKERS = re.compile(
    r"\b(press release|media release|announced today|is pleased to|we are delighted|"
    r"on behalf of|for immediate release)\b",
    re.IGNORECASE,
)

DEFAULT_WEIGHTS = {"authority": 0.30, "recency": 0.20, "prominence": 0.15,
                   "locale": 0.15, "novelty": 0.10, "desk_fit": 0.10}
DEFAULT_TAU = {"news": 8.0, "features": 48.0, "opinion": 48.0, "editorial": 48.0}
DEFAULT_LOCALE = {"national": 1.0, "home_state_score": 0.9, "world": 0.7,
                  "foreign_domestic": 0.5, "home_state": "odisha"}
DEFAULT_PENALTIES = {"short_body": 0.15, "short_body_words": 400, "press_release": 0.30,
                     "opinion_headline_in_news": 0.25, "paywalled_full_text": 0.50}

OPINION_DESKS = {"opinion", "editorial", "features"}
WORLD_DESKS = {"world"}


@dataclass(slots=True)
class Scorable:
    """Everything the score needs about one story."""

    story_id: int
    headline: str = ""
    section: str = "national"
    authority: float = 0.75
    outlets: int = 1
    body_words: int = 0
    published_at: dt.datetime | None = None
    novelty: str | None = None
    novelty_score: float = 0.0
    section_confidence: float = 0.0
    rights: str = "excerpt"
    summary: str = ""
    source_key: str = ""
    entities: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Score:
    total: float
    parts: dict[str, float]
    penalties: dict[str, float]

    def as_dict(self) -> dict[str, object]:
        return {"total": round(self.total, 4),
                "parts": {k: round(v, 4) for k, v in self.parts.items()},
                "penalties": {k: round(v, 4) for k, v in self.penalties.items()}}


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def recency(published_at: dt.datetime | None, now: dt.datetime, tau_hours: float) -> float:
    """exp(-age/tau). Undated copy scores zero here, and the filter already dropped it."""
    if published_at is None:
        return 0.0
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=dt.timezone.utc)
    age_hours = max(0.0, (now - published_at).total_seconds() / 3600)
    return _clamp(math.exp(-age_hours / max(1e-6, tau_hours)))


def prominence(outlets: int) -> float:
    return _clamp(math.log(1 + max(1, outlets)) / math.log(PROMINENCE_CEILING))


def locale_score(section: str, locale_cfg: dict | None = None) -> float:
    cfg = {**DEFAULT_LOCALE, **(locale_cfg or {})}
    if section in ("national", "politics"):
        return cfg["national"]
    if section == cfg["home_state"] or section in ("states", "city", "odisha"):
        return cfg["home_state_score"]
    if section in WORLD_DESKS:
        return cfg["world"]
    return cfg["foreign_domestic"]


def novelty_score(verdict: str | None, score: float) -> float:
    """1.0 for something unseen this week, 0 for a repeat, partial for a follow-up."""
    if verdict == "repeat":
        return 0.0
    if verdict == "followup":
        return 0.55
    if verdict == "new":
        return 1.0
    return 0.75 if not score else _clamp(1.0 - score)


def score_story(story: Scorable, *, now: dt.datetime, policy: dict | None = None) -> Score:
    policy = policy or {}
    weights = {**DEFAULT_WEIGHTS, **(policy.get("weights") or {})}
    tau_map = {**DEFAULT_TAU, **(policy.get("tau_hours") or {})}
    penalty_cfg = {**DEFAULT_PENALTIES, **(policy.get("penalties") or {})}

    tau = tau_map["features"] if story.section in OPINION_DESKS else tau_map["news"]
    parts = {
        "authority": _clamp(story.authority),
        "recency": recency(story.published_at, now, tau),
        "prominence": prominence(story.outlets),
        "locale": locale_score(story.section, policy.get("locale")),
        "novelty": novelty_score(story.novelty, story.novelty_score),
        "desk_fit": _clamp(story.section_confidence),
    }
    total = sum(weights[k] * parts[k] for k in parts)

    penalties: dict[str, float] = {}
    if story.body_words and story.body_words < penalty_cfg["short_body_words"]:
        penalties["short_body"] = penalty_cfg["short_body"]
    if PRESS_RELEASE_MARKERS.search(f"{story.summary} {story.headline}"):
        penalties["press_release"] = penalty_cfg["press_release"]
    if story.section not in OPINION_DESKS and OPINION_HEADLINE.search(story.headline or ""):
        penalties["opinion_headline_in_news"] = penalty_cfg["opinion_headline_in_news"]
    if story.rights == "headline_link":
        # Spec 7.2's paywall penalty applies to full-text mode; in headline_link
        # mode the story never had a body, so the penalty is not a fairness
        # correction but a statement that it cannot fill a column on its own.
        penalties["paywalled_full_text"] = penalty_cfg["paywalled_full_text"]

    total = _clamp(total - sum(penalties.values()))
    return Score(total=total, parts=parts, penalties=penalties)
