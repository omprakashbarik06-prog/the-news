"""Stage 6, step three: house style.

Spec 8.4. Every rule here is a *format* change - numerals, dates, currency, verbs.
None of them touches a fact, which is what keeps the heuristic path safe to run
unattended. The rules live in config/style.yaml because you will argue about them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
MONTH_RE = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"

#: 17/12/2026 and 2026-12-17 both become 17 December 2026.
DATE_DMY = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DATE_MDY = re.compile(rf"\b{MONTH_RE}\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.IGNORECASE)

PERCENT = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
CURRENCY_CR = re.compile(r"\bRs\.?\s*(\d+(?:\.\d+)?)\s*(crore|lakh|cr)\b", re.IGNORECASE)
DOLLAR = re.compile(r"\$\s*(\d+(?:\.\d+)?)\s*(billion|million|bn|mn)\b", re.IGNORECASE)
EN_DASH_RANGE = re.compile(r"\b(\d{4})\s*[-–]\s*(\d{4})\b")

BANNED_VERBS = {
    "claimed": "said", "admitted": "said", "revealed": "said",
    "insisted": "said", "slammed": "criticised", "lashed out at": "criticised",
}


@dataclass(slots=True)
class Styled:
    paragraphs: list[str] = field(default_factory=list)
    changes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def note(self, reason: str) -> None:
        self.changes[reason] = self.changes.get(reason, 0) + 1


def _indian_grouping(digits: str) -> str:
    """1,20,000 not 120,000 - spec 8.4's Indian grouping rule."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def apply_style(text: str, config: dict | None = None) -> tuple[str, list[str]]:
    """Apply the style sheet to one paragraph. Returns (text, change names)."""
    cfg = config or {}
    changes: list[str] = []
    original = text

    # dates
    def dmy(m):
        day, month, year = m.group(1), m.group(2), m.group(3)
        return f"{int(day)} {MONTHS[int(month) - 1]} {year}" if 1 <= int(month) <= 12 else m.group(0)

    def iso(m):
        year, month, day = m.group(1), int(m.group(2)), int(m.group(3))
        return f"{int(day)} {MONTHS[month - 1]} {year}" if 1 <= month <= 12 else m.group(0)

    def mdy(m):
        month = m.group(1)
        month = next((x for x in MONTHS if x.lower().startswith(month[:3].lower())), None)
        return f"{int(m.group(2))} {month} {m.group(3)}" if month else m.group(0)

    if cfg.get("dates", {}).get("format"):
        text = DATE_DMY.sub(dmy, text)
        text = DATE_ISO.sub(iso, text)
        text = DATE_MDY.sub(mdy, text)
        if text != original:
            changes.append("date")

    # percent: the word, not the sign
    if cfg.get("percent", {}).get("use_word", True):
        before = text
        text = PERCENT.sub(lambda m: f"{m.group(1)} percent", text)
        if text != before:
            changes.append("percent")

    # currency: Indian grouping, crore and lakh kept, dollar in brackets left alone
    if cfg.get("currency", {}).get("symbol"):
        before = text
        def crore_lakh(m):
            # "cr" normalises to "crore"; "crore" must not be rewritten again,
            # which is how "crore" became "croreore" on the first attempt
            unit = m.group(2).lower()
            unit = "crore" if unit.startswith("cr") else "lakh"
            return f"Rs {_indian_grouping(m.group(1))} {unit}"

        text = CURRENCY_CR.sub(crore_lakh, text)
        if text != before:
            changes.append("currency")

    # en dash for a year range
    before = text
    text = EN_DASH_RANGE.sub(lambda m: f"{m.group(1)}\u2013{m.group(2)}", text)
    if text != before:
        changes.append("dash")

    # attribution: neutral verbs only
    before = text
    for banned, neutral in BANNED_VERBS.items():
        text = re.sub(rf"\b{banned}\b", neutral, text, flags=re.IGNORECASE)
    if text != before:
        changes.append("attribution")

    return text, changes


def style_paragraphs(paragraphs: list[str], config: dict | None = None,
                     *, max_sentence_words: int = 40) -> Styled:
    out = Styled()
    for para in paragraphs:
        styled, changes = apply_style(para, config)
        for change in changes:
            out.note(change)
        out.paragraphs.append(styled)
        for sentence in re.split(r"(?<=[.!?])\s+", styled):
            if len(sentence.split()) > max_sentence_words:
                out.warnings.append(f"sentence of {len(sentence.split())} words")
    return out
