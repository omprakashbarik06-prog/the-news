"""Is this copy in English? Ask the text, not the feed.

The pipeline used to take an article's language from the feed that carried it:

    language=item.language or spec.language

That is the publisher's claim about its feed, not a fact about the article. A source
configured as English - or one that says nothing and defaults to English - stamps every
item it carries as English. One edition printed a Finnish article and a Portuguese one
across the top of page 10, both labelled ``en``, because nobody ever looked at the words.

There is no room for a language-detection dependency here: this runs on every article of
every edition, and a wrong answer costs a page. The test is deliberately narrow - we do
not need to know WHICH language it is, only whether it reads as English - and it uses
three signals that are cheap and hard to fool:

  script      a large share of letters outside the Latin alphabet is not English, and
              is also copy the type cannot set
  diacritics  English uses almost none; Finnish, Portuguese, Vietnamese and Turkish use
              many, and a high rate is decisive even in a short headline
  stopwords   the handful of words that make up a quarter of any English sentence. Their
              absence over a paragraph is the strongest single signal there is
"""

from __future__ import annotations

import re
import unicodedata

#: The words that carry English prose. Chosen for frequency, not completeness: this is
#: a ratio test, so a short common list is better than a long rare one.
STOPWORDS = frozenset("""
the of and to in is that for it with as was on be at by this from or an are not but
they have has will would can which their his her its we you he she them there been
were who had said also when what more one about would could should may might must
than then these those into over after before under between out up down off again
""".split())

#: Below this share of stopwords, a paragraph is not English prose.
#:
#: Measured on the corpus rather than guessed. English copy - including headline-heavy
#: market wraps, which drop most function words - runs at 0.07 to 0.08. Finnish and
#: Portuguese run at 0.00, because not one of their words is in the English list. The
#: first draft of this threshold was 0.10 and it condemned 125 perfectly good English
#: articles; 0.035 sits in the gap with room on both sides.
MIN_STOPWORD_RATIO = 0.035

#: Above this share of accented letters, it is not English. English runs under 1 per
#: cent even with loanwords and names.
MAX_ACCENT_RATIO = 0.04

#: Above this share of non-Latin letters, it is not English - and the type cannot draw it.
MAX_FOREIGN_SCRIPT_RATIO = 0.10

#: How much of the copy the script and diacritic tests look at. The lead decides the
#: language; a quotation later in the body does not change it.
LEAD_CHARS = 400

#: Shorter than this and the stopword ratio is noise; rely on script and diacritics.
#:
#: Twelve was too few. A bare headline - "Tech picks: Indiabulls favours DLF, Sun Pharma"
#: - is all proper nouns and carries no function words at all, so a 12-word floor
#: condemned four perfectly good English headlines. The Finnish and Portuguese articles
#: that started this were caught by their diacritics, not by their vocabulary, and those
#: two signals need very different amounts of evidence.
MIN_WORDS_FOR_RATIO = 25

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def _letters(text: str) -> list[str]:
    return [ch for ch in text if ch.isalpha()]


def looks_english(text: str) -> bool:
    """True when the copy reads as English. Deliberately conservative in one direction:
    it would rather pass an odd English sentence than reject a real one."""
    text = (text or "").strip()
    if not text:
        return True                      # nothing to judge; let the other filters work
    # Script and diacritics are judged on the LEAD, not the whole body. An English
    # article that quotes a Hebrew statement - a real case in the corpus - carries a
    # foreign block a few hundred characters in, and condemning it on that basis would
    # throw away good reporting. The opening is what tells you the language.
    lead = text[:LEAD_CHARS]
    letters = _letters(lead)
    if not letters:
        return True                      # digits and punctuation: a table, not prose

    foreign = sum(1 for ch in letters
                  if unicodedata.name(ch, "").startswith(("CYRILLIC", "ARABIC", "HEBREW",
                                                          "DEVANAGARI", "CJK", "HIRAGANA",
                                                          "KATAKANA", "HANGUL", "THAI",
                                                          "BENGALI", "TAMIL", "TELUGU",
                                                          "KANNADA", "MALAYALAM", "GUJARATI",
                                                          "GURMUKHI", "ORIYA", "SINHALA")))
    if foreign / len(letters) > MAX_FOREIGN_SCRIPT_RATIO:
        return False

    accented = sum(1 for ch in letters if unicodedata.combining(ch) or ord(ch) > 127)
    if accented / len(letters) > MAX_ACCENT_RATIO:
        return False

    words = [w.lower() for w in _WORD.findall(text)]
    if len(words) < MIN_WORDS_FOR_RATIO:
        return True                      # too short to judge on vocabulary alone

    hits = sum(1 for w in words if w in STOPWORDS)
    return hits / len(words) >= MIN_STOPWORD_RATIO


def language_of(title: str, body: str = "") -> str:
    """``en`` or ``other``. We never need the name of the other language, only that the
    page cannot read it."""
    sample = f"{title or ''} {body or ''}".strip()
    return "en" if looks_english(sample) else "other"
