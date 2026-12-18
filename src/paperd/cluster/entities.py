"""Entity extraction without a model.

Spec 6.3 groups stories by "two shared entities or cosine 0.82". The cosine half
needs an embedding model; the entity half needs NER. Neither is available offline
in this project, so both are approximated with something honest and deterministic:

* entities: capitalised runs (1 to 4 words, allowing a lowercase "of/the/and"),
  all-caps acronyms, and numeric figures of three digits or more. A stoplist drops
  sentence starters, weekdays, months and newsroom filler.
* similarity: token Jaccard over title plus lead, plus SimHash distance, as a
  stand-in for cosine. Named thresholds, tunable, in stories.py.

That is weaker than a real NER model on Indian proper nouns, and it will
occasionally miss a match it should catch. It is also free, reproducible and
debuggable - which matters more here, because a wrong cluster shows up as two
unrelated stories sharing a page, and someone has to be able to explain it.
"""

from __future__ import annotations

import re
from typing import Iterable

#: Capitalised run, optionally joined by lower-case connectives ("Ministry of
#: Finance", "Board of Control for Cricket").
ENTITY_RE = re.compile(
    r"\b(?:[A-Z][A-Za-z0-9&.'-]*)(?:\s+(?:of|the|and|for|on|in|de|van)\s+[A-Z][A-Za-z0-9&.'-]*"
    r"|\s+[A-Z][A-Za-z0-9&.'-]*){0,3}\b"
)

#: Three digits or more, optionally with a decimal: "1.74", "26000", "114".
NUMBER_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")

#: A single capitalised word. Phrase matching alone fails the job: "Odisha and
#: Chhattisgarh" and "Odisha, Chhattisgarh" are the same two entities written two
#: ways, and only token-level matching sees that.
TOKEN_RE = re.compile(r"\b[A-Z][A-Za-z0-9&.'-]*\b")

#: Sentence boundaries, so a phrase never runs across a full stop.
SENTENCE_RE = re.compile(r"(?<=[.!?;:])\s+")

STOP = {
    # sentence starters and connectives that get capitalised
    "the", "a", "an", "and", "but", "or", "if", "as", "at", "by", "for", "from", "in",
    "into", "of", "on", "over", "to", "with", "without", "after", "before", "during",
    "this", "that", "these", "those", "it", "its", "he", "she", "they", "we", "you",
    "his", "her", "their", "our", "your", "who", "what", "when", "where", "why", "how",
    # days and months
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "today", "yesterday", "tomorrow",
    # newsroom filler that is capitalised but carries no identity
    "mr", "mrs", "ms", "dr", "shri", "smt", "says", "said", "read", "also", "watch",
    "live", "update", "updates", "breaking", "exclusive", "opinion", "editorial",
    "photo", "video", "file", "reuters", "pti", "afp", "ians", "ani",
    # capitalised because they open a sentence, not because they name anything
    "according", "however", "meanwhile", "despite", "though", "while", "since",
    "here", "there", "your", "our", "their", "his", "her", "its", "this", "these",
    "now", "then", "also", "avoid", "watch", "listen", "explained", "review",
}

#: Words that are capitalised in headlines but are not entities on their own.
#: Capitalised but not an identity on its own: two unrelated Bills both say "Bill",
#: and matching on that would put two different stories on one page. The phrase
#: ("Odisha Assembly", "Supreme Court") still counts, because it is specific.
GENERIC = {
    "india", "indian", "government", "centre", "center", "state", "states", "court",
    "police", "minister", "ministry", "parliament", "assembly", "party", "leader",
    "chief", "report", "news", "story", "year", "years", "day", "days", "week",
    "bill", "act", "order", "case", "plan", "policy", "scheme", "budget", "panel",
    "committee", "board", "council", "commission", "survey", "data", "study",
}


def _clean(token: str) -> str:
    return token.strip(" .,'\"()").lower()


def extract_entities(text: str | None) -> set[str]:
    """Capitalised names, acronyms and figures in a piece of text."""
    if not text:
        return set()
    found: set[str] = set()

    for sentence in SENTENCE_RE.split(text):
        # 1. individual names, so different phrasings of the same list still meet
        for token in TOKEN_RE.finditer(sentence):
            word = _clean(token.group(0))
            if not word or word in STOP or word in GENERIC:
                continue
            is_acronym = token.group(0).isupper() and 2 <= len(word) <= 6
            if not is_acronym and len(word) < 4:
                continue
            found.add(word)

        # 2. the full phrase, which is a stronger signal when it does match, plus
        #    every two-word run inside it: "Chief Minister Mohan Majhi" must also
        #    match a later "Mohan Majhi said".
        for match in ENTITY_RE.finditer(sentence):
            phrase = _clean(match.group(0))
            words = phrase.split()
            if len(words) < 2 or phrase in STOP or phrase in GENERIC:
                continue
            if words[-1] in STOP:            # "bill on thursday" is not a name
                continue
            found.add(phrase)
            for i in range(len(words) - 1):
                pair = f"{words[i]} {words[i + 1]}"
                if words[i] not in STOP and words[i + 1] not in STOP:
                    found.add(pair)

    for match in NUMBER_RE.finditer(text):
        digits = match.group(0).replace(",", "")
        if len(digits.replace(".", "")) >= 3:
            found.add("#" + digits)

    return found


def overlap(a: Iterable[str], b: Iterable[str]) -> int:
    return len(set(a) & set(b))
