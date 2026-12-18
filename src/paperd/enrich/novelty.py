"""Stage 4: what a story is about, and whether it is actually news today.

Spec 7 asks enrich to attach entities and to score novelty against the previous
seven editions. The operating rule from the brief is sharper than the spec's:

    ignore what was already covered yesterday, unless there is a follow-up

So the useful output is not a similarity number, it is a three-way verdict:

* ``new``      - no story in the previous seven editions describes this event.
* ``followup`` - it was covered, but something is different: a new named party, a
                 new figure, or a material development hours after the last report.
* ``repeat``   - it was covered and nothing has changed. This is what the front
                 page drops, and dropping it is the whole point: without this
                 stage the paper reprints yesterday's arrests and yesterday's
                 rate decision under a fresh timestamp.

Both halves are deliberately cheap and explainable. Entities come from the regex
extractor in cluster/entities.py, so a wrong verdict can be traced to two entity
sets rather than to an opaque score.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from paperd.cluster.entities import overlap

#: Entity Jaccard at or above this means "the same event, reported again".
MATCH_JACCARD = 0.50
#: ... or this many shared entities that are rare in the current window.
MATCH_SHARED_RARE = 2
#: How far back to look for prior coverage.
LOOKBACK = dt.timedelta(days=7)
#: A development this many hours after the last report counts as new information,
#: even when nothing else changed (a verdict, an arrest, a toll).
FOLLOWUP_AFTER = dt.timedelta(hours=6)

NEW, FOLLOWUP, REPEAT = "new", "followup", "repeat"


@dataclass(slots=True)
class StoryFacts:
    """The slice of a story novelty needs."""

    id: int
    entities: set[str] = field(default_factory=set)
    published_at: dt.datetime | None = None
    edition_date: dt.date | None = None


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def distinct_names(entities: set[str]) -> set[str]:
    """Drop overlapping phrases, keeping the longest.

    The extractor emits a phrase and its two-word runs, so "Indian Super League"
    arrives as "indian super", "indian super league" and "league". Counting those
    as three new parties turned a single new name into a false follow-up.
    """
    names = {e for e in entities if not is_figure(e)}
    ordered = sorted(names, key=len, reverse=True)
    kept: list[str] = []
    for name in ordered:
        if not any(name in longer and name != longer for longer in kept):
            kept.append(name)
    return set(kept)


def is_figure(entity: str) -> bool:
    """Figures are the numeric pseudo-entities ('#1.74'): a changed toll or rate."""
    return entity.startswith("#")


def _matches(current: StoryFacts, previous: StoryFacts, df: dict[str, int], total: int) -> tuple[bool, float]:
    score = jaccard(current.entities, previous.entities)
    if score >= MATCH_JACCARD:
        return True, score
    shared = current.entities & previous.entities
    if len(shared) >= MATCH_SHARED_RARE:
        cutoff = max(3, int(total * 0.02))
        if sum(1 for e in shared if df.get(e, 0) <= cutoff) >= MATCH_SHARED_RARE:
            return True, score
    return False, score


def classify(current: StoryFacts, previous_stories: list[StoryFacts],
             df: dict[str, int] | None = None, total: int = 0) -> tuple[str, int | None, float, str]:
    """(verdict, previous story id, score, why)."""
    df = df or {}
    best: tuple[float, StoryFacts] | None = None
    for previous in previous_stories:
        matched, score = _matches(current, previous, df, total)
        if matched and (best is None or score > best[0]):
            best = (score, previous)

    if best is None:
        return NEW, None, 0.0, "no prior coverage in seven days"

    score, previous = best
    new_entities = current.entities - previous.entities
    new_figures = {e for e in new_entities if is_figure(e)}
    new_names = {n for n in distinct_names(new_entities) if len(n) > 3}

    # A changed figure is new information on its own: a toll, a rate, a count.
    if new_figures:
        return FOLLOWUP, previous.id, score, f"new figures: {', '.join(sorted(new_figures)[:3])}"

    # Two new named parties is a different story, not a development of the old one.
    if len(new_names) >= 2:
        return FOLLOWUP, previous.id, score, f"new parties: {', '.join(sorted(new_names)[:3])}"

    # Time alone is NOT new information. Measured: treating "reported more than six
    # hours ago" as a development turned every next-day repeat into a follow-up,
    # which is the one verdict this stage exists to produce. Time only counts
    # alongside something new - one new named party plus a later report.
    gap = None
    if current.published_at and previous.published_at:
        gap = current.published_at - previous.published_at
    if new_names and gap is not None and gap >= FOLLOWUP_AFTER:
        only = ", ".join(sorted(new_names)[:2])
        return (FOLLOWUP, previous.id, score,
                f"{only} + {gap.total_seconds() / 3600:.0f}h after the last report")

    return REPEAT, previous.id, score, "same event, nothing new"
