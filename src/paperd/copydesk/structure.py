"""Stage 6, step two: give the copy a newspaper's shape.

Spec 8.3. Five rules, and the first two of them are about what must survive rather
than what must change: the first two paragraphs are the story, and a quotation is
never cut in the middle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: A leading all-caps place name and a colon: "NEW DELHI:", "BHUBANESWAR:".
DATELINE = re.compile(r"^([A-Z][A-Z\s.'-]{2,30}):\s*")

#: A byline line: "By Name", "Written by Name".
BYLINE = re.compile(r"^\s*(by|written by|words by)\s+([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){0,3})",
                    re.IGNORECASE)

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
JOB_TITLE = re.compile(
    r",?\s*(is|a|an)?\s*(senior |deputy |assistant |special |chief )?"
    r"(correspondent|editor|reporter|journalist|writer|columnist|anchor)\b[^.]*",
    re.IGNORECASE)

#: Quotation marks, straight and curly.
OPEN_QUOTES = "\"\u201c"
CLOSE_QUOTES = "\"\u201d"

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\u201c])")


@dataclass(slots=True)
class Structured:
    dateline: str = ""
    byline: str = ""
    paragraphs: list[str] = field(default_factory=list)
    #: indexes protected from every later cut
    protected: set[int] = field(default_factory=set)
    notes: dict[str, int] = field(default_factory=dict)

    def note(self, reason: str) -> None:
        self.notes[reason] = self.notes.get(reason, 0) + 1


def split_sentences(paragraph: str) -> list[str]:
    return [s for s in SENTENCE_END.split(paragraph.strip()) if s.strip()]


def is_quoted(paragraph: str) -> bool:
    """True when the paragraph carries a direct quotation with attribution."""
    if not any(q in paragraph for q in OPEN_QUOTES):
        return False
    has_attribution = bool(re.search(r"\b(said|told|added|asked|replied|stated)\b",
                                      paragraph, re.IGNORECASE))
    return has_attribution or paragraph.count('"') >= 2 or paragraph.count("\u201c") >= 1


def cut_safe(paragraph: str) -> bool:
    """A quotation must never be cut in the middle: if it goes, it goes whole.

    Straight double quotes count as pairs, not as opens and closes - they are the
    same character, so counting them in both sets made every paragraph look
    balanced, including one that was not.
    """
    opens = paragraph.count("\u201c")
    closes = paragraph.count("\u201d")
    straight = paragraph.count('"')
    return opens == closes and straight % 2 == 0


def structure(paragraphs: list[str], *, max_paragraph_words: int = 90) -> Structured:
    """Dateline, byline, protection flags and paragraph repair. Spec 8.3."""
    out = Structured()
    body = [p.strip() for p in paragraphs if p and p.strip()]
    if not body:
        return out

    # dateline: lifted into its own element, not left inside the first sentence
    match = DATELINE.match(body[0])
    if match:
        out.dateline = match.group(1).strip().upper()
        remainder = body[0][match.end():].strip()
        if remainder:
            body[0] = remainder
        else:
            body.pop(0)

    # byline: keep the name, drop job titles and addresses. Look at the first two
    # paragraphs, because a dateline line is often followed by its own byline line.
    for index in range(min(2, len(body))):
        if BYLINE.match(body[index]) and len(body[index].split()) <= 14:
            line = body.pop(index)
            name = BYLINE.match(line).group(2).strip()
            out.byline = f"By {name}"
            out.note("byline_cleaned")
            break

    if out.byline:
        out.byline = JOB_TITLE.sub("", out.byline)
        out.byline = EMAIL.sub("", out.byline).strip(" ,;")

    # paragraph repair: split anything over the limit at a sentence boundary,
    # because a newspaper paragraph is short by convention
    repaired: list[str] = []
    for para in body:
        if len(para.split()) <= max_paragraph_words:
            repaired.append(para)
            continue
        sentences = split_sentences(para)
        if len(sentences) < 2:
            repaired.append(para)
            continue
        chunk: list[str] = []
        for sentence in sentences:
            chunk.append(sentence)
            if len(" ".join(chunk).split()) >= max_paragraph_words * 0.6:
                repaired.append(" ".join(chunk).strip())
                chunk = []
        if chunk:
            repaired.append(" ".join(chunk).strip())
        out.note("paragraph_split")

    out.paragraphs = repaired

    # protection: the first two paragraphs are the story
    out.protected = set(range(min(2, len(out.paragraphs))))
    for index, para in enumerate(out.paragraphs):
        if is_quoted(para) and cut_safe(para):
            out.protected.add(index)

    return out
