"""Headline fitting: the size is a function of the words and the width.

Spec 9.4. Walk a size ladder down from the design maximum and take the first size
that satisfies three conditions: the wrapped line count fits the slot, no line
holds a single word, and no line ends on a preposition or an article. If no size
works, shorten the headline rather than shrinking below 14 pt - which is what a
sub-editor does, and what keeps a page readable.

Widths come from real Helvetica metrics, so the line counts are measured rather
than estimated from an average character width.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from reportlab.pdfbase.pdfmetrics import stringWidth

#: Spec 9.4's ladders.
LEAD_LADDER = [34, 30, 26, 22]
STANDARD_LADDER = [18, 16, 14]
MIN_PT = 14

#: A line must not end on one of these.
WEAK_ENDINGS = {
    "a", "an", "the", "of", "to", "in", "on", "for", "with", "and", "or", "but",
    "at", "by", "from", "as", "into", "over", "under", "after", "before", "than",
}

COLON_CLAUSE = re.compile(r"^(.+?):\s+.+$")
TRAILING_PP = re.compile(r"\s+(?:in|on|at|for|with|after|before|over|under|from)\s+[^,]{1,40}$",
                         re.IGNORECASE)


@dataclass(slots=True)
class FittedHeadline:
    text: str
    size: int
    lines: list[str]
    deck: str = ""
    shortened: str = ""
    ok: bool = True


def wrap(text: str, width_pt: float, size: int, font: str = "Helvetica-Bold") -> list[str]:
    """Greedy wrap at a real measured width. Returns the lines."""
    words = text.split()
    if not words:
        return []
    lines, current = [], words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if stringWidth(candidate, font, size) <= width_pt:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _acceptable(lines: list[str], max_lines: int) -> bool:
    if not lines or len(lines) > max_lines:
        return False
    if any(len(line.split()) == 1 and len(lines) > 1 for line in lines):
        return False
    for line in lines[:-1]:                    # a wrapped line must not end weakly
        last = line.rstrip(".,;:!?").split()[-1].lower()
        if last in WEAK_ENDINGS:
            return False
    return True


def shorten(text: str) -> list[str]:
    """The shortening ladder of spec 9.4, in order."""
    candidates: list[str] = []
    match = COLON_CLAUSE.match(text)
    if match:
        candidates.append(match.group(1).strip())
    stripped = TRAILING_PP.sub("", text).strip()
    if stripped and stripped != text:
        candidates.append(stripped)
    return candidates


def fit_headline(text: str, width_pt: float, *, ladder: list[int] | None = None,
                 max_lines: int = 3, deck: str = "",
                 font: str = "Helvetica-Bold") -> FittedHeadline:
    """Fit a headline to the slot width, shortening rather than going below 14 pt.

    ``font`` must be the face the headline will be drawn in. Measuring in Helvetica
    and drawing in a serif produced lines that ran past their box and collided with
    the neighbouring story - the fitter was right about the wrong typeface.
    """
    text = (text or "").strip()
    if not text:
        return FittedHeadline(text="", size=MIN_PT, lines=[], ok=False)

    sizes = ladder or (LEAD_LADDER if max_lines >= 2 else STANDARD_LADDER)
    for size in sizes:
        lines = wrap(text, width_pt, size, font)
        if _acceptable(lines, max_lines):
            return FittedHeadline(text=text, size=size, lines=lines, deck=deck)

    # no size fits: shorten, and try again at the smallest acceptable size
    for shorter in shorten(text):
        for size in sizes:
            lines = wrap(shorter, width_pt, size, font)
            if _acceptable(lines, max_lines):
                return FittedHeadline(text=shorter, size=size, lines=lines,
                                      deck=deck, shortened=shorter)

    # last resort, the move a human sub-editor makes: promote the deck
    if deck:
        for size in sizes:
            lines = wrap(deck, width_pt, size, font)
            if _acceptable(lines, max_lines):
                return FittedHeadline(text=deck, size=size, lines=lines,
                                      deck=text, shortened=deck)

    size = max(MIN_PT, min(sizes))
    lines = wrap(text, width_pt, size, font)
    return FittedHeadline(text=text, size=size, lines=lines, deck=deck, ok=False)
