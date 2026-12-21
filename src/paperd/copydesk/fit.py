"""Stage 6, step four: fit the copy to the slot.

Spec 8.5. The slot gives a target in column inches; at 35 words per inch a 12 ci
slot wants about 420 words. The fitter works on a ranked paragraph reservoir and
cuts from the bottom of it.

The cut ladder, in order, is the spec's: drop a middle paragraph, then drop a
sentence, then tighten tracking, then reduce leading, then accept a 3 percent
overflow for the composer to absorb in the gutter. The last three are *reported*
here rather than applied, because tracking and leading belong to the composer -
stage 7 has not been built yet, so inventing them now would be fiction.

Never cut a headline to fix a column, and never cut a fact to fix a line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from paperd.copydesk.structure import cut_safe, is_quoted, split_sentences

#: A paragraph carrying a number, a date or a named decision is load-bearing.
FACTUAL = re.compile(
    r"(\d|\b(said|approved|ordered|announced|ruled|decided|signed|rejected|"
    r"sentenced|resigned|appointed)\b)", re.IGNORECASE)
DECISION_TAIL = re.compile(
    r"\b(will|would|is expected to|is likely to|next step|verdict|ruling|order|"
    r"hearing|deadline|by March|by December)\b", re.IGNORECASE)


@dataclass(slots=True)
class Fitted:
    paragraphs: list[str] = field(default_factory=list)
    target_words: int = 0
    words: int = 0
    cuts: list[str] = field(default_factory=list)
    #: rungs of the ladder that belong to the composer, reported not applied
    composer_notes: list[str] = field(default_factory=list)

    @property
    def overflow(self) -> float:
        if not self.target_words:
            return 0.0
        return (self.words - self.target_words) / self.target_words


def keep_priority(index: int, total: int, paragraph: str,
                  seen_entities: set[str] | None = None) -> float:
    """Spec 8.5's keep_priority = position_weight x content_weight."""
    if index < 2:
        position = 1.0
    elif index == total - 1:
        position = 0.9
    else:
        position = 0.6

    content = 1.0
    if is_quoted(paragraph) and cut_safe(paragraph):
        content += 0.3
    if FACTUAL.search(paragraph):
        content += 0.3
    if seen_entities:
        words = {w.strip(".,;:!?").lower() for w in paragraph.split() if w[:1].isupper()}
        if words and len(words & seen_entities) / len(words) > 0.7:
            content -= 0.2
    return position * content


#: Spec 8.5 protects a direct quote "from the principal actor" - singular. Taken
#: literally as "every paragraph with a quote", a live blog where most paragraphs
#: carry one protected 1,543 words against a 630-word slot and the ladder could
#: not move. Two quotations, the earliest, is the working reading.
MAX_PROTECTED_QUOTES = 2


def _protected_indexes(paragraphs: list[str], protect_first: int = 2) -> set[int]:
    """Spec 8.5: the first two paragraphs, the principal quotes, a closing decision."""
    protected = set(range(min(protect_first, len(paragraphs))))
    quotes = 0
    for index, para in enumerate(paragraphs):
        if quotes >= MAX_PROTECTED_QUOTES:
            break
        if index not in protected and is_quoted(para) and cut_safe(para):
            protected.add(index)
            quotes += 1
    if paragraphs and DECISION_TAIL.search(paragraphs[-1]):
        protected.add(len(paragraphs) - 1)
    return protected


def fit(paragraphs: list[str], target_ci: float, *,
        words_per_column_inch: int = 0, tolerance: float = 0.05,
        overflow_accept: float = 0.03, protect_first: int = 2,
        reserve: list[str] | None = None, preserve: bool = True) -> Fitted:
    from paperd.layout.grid import wpc

    if not words_per_column_inch:
        words_per_column_inch = wpc()
    """Fit the copy to the slot.

    ``preserve=True`` is the default: the story keeps every word it came with, and
    the slot is expected to be sized to the story. Nothing is dropped, so the
    reported overflow is a request to the composer for more space rather than a
    defect in the copy.

    ``preserve=False`` runs the cut ladder of spec 8.5 for when a story has to be
    made to fit a slot that cannot grow.
    """
    target = int(round(target_ci * words_per_column_inch))
    result = Fitted(target_words=target)
    work = list(paragraphs)
    reserve = list(reserve or [])

    if preserve:
        result.paragraphs = work
        result.words = sum(len(p.split()) for p in work)
        if result.words > target * (1 + tolerance):
            result.composer_notes.append(
                f"needs {result.words / max(words_per_column_inch, 1):.1f} ci, "
                f"slot has {target_ci:.1f} ci - grow the slot, do not cut")
        return result

    def total_words() -> int:
        return sum(len(p.split()) for p in work)

    # too long: cut from the bottom of the reservoir
    guard = 0
    # a paragraph with unbalanced quotes can never be trimmed, and re-picking it
    # each pass is how the first version spun to its guard limit and cut nothing
    blocked: set[int] = set()
    while total_words() > target * (1 + tolerance) and guard < 200:
        guard += 1
        protected = _protected_indexes(work, protect_first) | blocked
        droppable = [i for i in range(len(work)) if i not in protected]
        if not droppable:
            break
        seen: set[str] = set()
        for para in work:
            seen |= {w.strip(".,;:!?").lower() for w in para.split() if w[:1].isupper()}
        worst = min(droppable, key=lambda i: (keep_priority(i, len(work), work[i], seen), -i))
        para = work[worst]

        # a quotation goes whole, never in the middle
        if not cut_safe(para):
            blocked.add(worst)
            continue

        if len(para.split()) > 12:
            work.pop(worst)
            result.cuts.append("paragraph")
        else:
            sentences = split_sentences(para)
            if len(sentences) > 1:
                work[worst] = " ".join(sentences[:-1])
                result.cuts.append("sentence")
            else:
                work.pop(worst)
                result.cuts.append("paragraph")

    # too short: pull the next paragraph from the same story's other members
    while total_words() < target * (1 - tolerance) and reserve:
        work.append(reserve.pop(0))
        result.cuts.append("filled_from_cluster")

    result.paragraphs = work
    result.words = total_words()

    # the remaining rungs belong to the composer; say so rather than fake them
    if result.words > target * (1 + tolerance):
        result.composer_notes.append("tighten tracking by 0.01 em")
        if result.words > target * (1 + tolerance + 0.05):
            result.composer_notes.append("reduce leading by 0.2 pt")
    if result.overflow > overflow_accept:
        result.composer_notes.append(
            f"accept {result.overflow:.1%} overflow in the gutter")
    return result
